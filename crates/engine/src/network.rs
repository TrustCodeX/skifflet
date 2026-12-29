//! One live network generation, owned by this controller. Sockets and
//! processes are never reconstructed from stale ledger or PID records.
use super::*;
use engine::Intent;
use std::{
    cell::RefCell,
    io::{BufRead, BufReader},
    net::TcpListener,
    os::fd::{AsRawFd, OwnedFd},
    process::{Child, Command, Stdio},
};

pub const WEB: &str = "alpine-web";
pub const PUBLISHED: &str = "alpine-published";
pub const CLIENT: &str = "alpine-client";
const LOCAL: &str = "127.0.0.1:18080";
const HELPER: &str = include_str!("../network.py");
pub fn mode(args: &[&str]) -> Option<&'static str> {
    match args {
        ["--network", "lab", "--", "web"] => Some(WEB),
        ["--network", "lab", "--publish", "127.0.0.1:18080:8080", "--", "web"] => Some(PUBLISHED),
        ["--network", "lab", "--", "client"] => Some(CLIENT),
        _ => None,
    }
}
pub fn enabled(mode: &str) -> bool {
    matches!(mode, WEB | PUBLISHED | CLIENT)
}
pub fn workload<'a>(name: &'a str, mode: &str) -> &'a str {
    match mode {
        WEB | PUBLISHED => "lab-web",
        CLIENT => "lab-client",
        _ => name,
    }
}

#[derive(Default)]
pub struct Network(RefCell<Option<Lease>>);
pub struct Lease {
    owner: String,
    reservation: Option<TcpListener>,
    helper: Option<Child>,
    inode: u64,
}
impl Drop for Lease {
    fn drop(&mut self) {
        if let Some(mut child) = self.helper.take() {
            let _ = child.kill();
            let _ = child.wait();
        }
    }
}

impl Lease {
    fn active(&mut self) -> bool {
        self.inode != 0
            && self
                .helper
                .as_mut()
                .is_some_and(|p| matches!(p.try_wait(), Ok(None)))
    }
    fn attach(&mut self, i: &Intent, fields: &host::Fields) -> Result<()> {
        ensure!(Some(&self.owner) == i.network.as_ref());
        let mut cmd = Command::new("/usr/bin/python3");
        cmd.env_clear()
            .env("LC_ALL", "C")
            .args(["-IBu", "-c", HELPER]);
        let role = match i.profile.as_str() {
            CLIENT => "client",
            WEB => "web",
            PUBLISHED => "published",
            _ => anyhow::bail!("invalid network role"),
        };
        cmd.args([role, &i.id, &fields["pid"], &fields["start"]]);
        cmd.stdin(Stdio::null());
        if role == "client" {
            ensure!(self.active());
            let pid = self.helper.as_ref().context("missing helper")?.id();
            let status = cmd
                .arg(pid.to_string())
                .arg(self.inode.to_string())
                .status()?;
            ensure!(status.success() && self.active(), "peer attachment failed");
        } else {
            ensure!(self.owner == i.id && self.helper.is_none());
            if role == "published" {
                let listener = self.reservation.take().context("missing reservation")?;
                ensure!(listener.local_addr()?.to_string() == LOCAL);
                cmd.stdin(Stdio::from(OwnedFd::from(listener)));
            }
            let mut child = cmd.args(["0", "0"]).stdout(Stdio::piped()).spawn()?;
            let output = child.stdout.take().context("helper stdout")?;
            self.helper = Some(child);
            let mut fds = libc::pollfd {
                fd: output.as_raw_fd(),
                events: libc::POLLIN,
                revents: 0,
            };
            // SAFETY: one live pipe descriptor, one valid pollfd.
            ensure!(
                unsafe { libc::poll(&mut fds, 1, 1600) } == 1,
                "helper startup timeout"
            );
            let mut line = String::new();
            BufReader::new(output).read_line(&mut line)?;
            self.inode = line.trim().parse().context("missing bridge identity")?;
            ensure!(self.active());
        }
        // The workload is still gated. Capture namespace identity before
        // a short-lived client can exit and its PID can be reused.
        let namespace = |pid: &str, kind: &str| -> Result<u64> {
            Ok(fs::metadata(format!("/proc/{pid}/ns/{kind}"))?.ino())
        };
        let pid = &fields["pid"];
        let mut proof = json!({"bridge":self.inode,"generation":self.owner});
        for kind in ["net", "mnt", "pid"] {
            let actual = namespace(pid, kind)?;
            ensure!(actual != namespace("self", kind)?);
            proof[kind] = json!(actual);
        }
        ensure!(proof["net"] != self.inode);
        host::live(i, fields, true)?;
        host::publish(&i.dir(), "verified-network", &proof.to_string())?;
        Ok(())
    }
}
impl Network {
    // Called after exact receipt replay, before the transaction. On rollback
    // the reservation drops without a helper ever seeing the descriptor.
    pub fn reserve(&self, i: &mut Intent) -> Result<Option<Lease>> {
        match i.profile.as_str() {
            WEB | PUBLISHED => {
                ensure!(self.0.borrow().is_none(), "network already owned");
                let reservation = if i.profile == PUBLISHED {
                    Some(TcpListener::bind(LOCAL)?)
                } else {
                    None
                };
                i.network = Some(i.id.clone());
                Ok(Some(Lease {
                    owner: i.id.clone(),
                    reservation,
                    helper: None,
                    inode: 0,
                }))
            }
            CLIENT => {
                let mut state = self.0.borrow_mut();
                let lease = state.as_mut().context("no web service")?;
                ensure!(lease.active(), "web service unavailable");
                i.network = Some(lease.owner.clone());
                Ok(None)
            }
            _ => Ok(None),
        }
    }
    pub fn commit(&self, lease: Option<Lease>) {
        if lease.is_some() {
            *self.0.borrow_mut() = lease;
        }
    }
    pub fn withdraw(&self, id: &str) {
        let mut state = self.0.borrow_mut();
        if state.as_ref().is_some_and(|lease| lease.owner == id) {
            state.take();
        }
    }
    pub fn attach(&self, i: &Intent, fields: &host::Fields) -> Result<()> {
        if enabled(&i.profile) {
            self.0
                .borrow_mut()
                .as_mut()
                .context("network lease lost")?
                .attach(i, fields)?;
        }
        Ok(())
    }
    pub fn lost(&self, i: &Intent) -> bool {
        enabled(&i.profile)
            && !self
                .0
                .borrow_mut()
                .as_mut()
                .is_some_and(|lease| Some(&lease.owner) == i.network.as_ref() && lease.active())
    }
    pub fn inspect(&self, i: &Intent, view: &mut Value) {
        if let Some(owner) = &i.network {
            let web = i.id == *owner;
            let requested = i.profile == PUBLISHED;
            let active = view["phase"] == "running" && !self.lost(i);
            view["network"] = json!({
                "name":"lab","generation":owner,"role":if web{"web"}else{"client"},
                "address":if web{"10.42.0.2"}else{"10.42.0.3"},
                "peer":"web:8080","requested":requested.then_some(LOCAL),
                "attached":active,"published":(requested&&active).then_some(LOCAL)
            });
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn only_exact_loopback_mapping() {
        for value in [
            "0.0.0.0:18080:8080",
            "18080:8080",
            "127.0.0.1:18080:80",
            "[::1]:18080:8080",
            "127.0.0.1:18080:8080/udp",
        ] {
            assert!(mode(&["--network", "lab", "--publish", value, "--", "web"]).is_none());
        }
        assert!(mode(&["--network", "host", "--", "web"]).is_none());
        assert!(mode(&[
            "--network",
            "lab",
            "--publish",
            "127.0.0.1:18080:8080",
            "--",
            "client"
        ])
        .is_none());
        assert_eq!(mode(&["--network", "lab", "--", "client"]), Some(CLIENT));
        assert_eq!(workload("alpine", WEB), workload("alpine", PUBLISHED));
        assert_ne!(workload("alpine", WEB), workload("alpine", CLIENT));
    }
}
