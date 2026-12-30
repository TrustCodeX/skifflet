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
pub const DB: &str = "alpine-counter-db";
pub const FRONT: &str = "alpine-counter-web";
pub const REDIS: &str = "redis";
pub const NGINX: &str = "nginx";
pub(super) const LOCAL: &str = "127.0.0.1:18080";
pub(super) const HELPER: &str = include_str!("../network.py");
pub fn mode(args: &[&str]) -> Option<&'static str> {
    match args {
        ["--network", "lab", "--", "web"] => Some(WEB),
        ["--network", "lab", "--publish", "127.0.0.1:18080:8080", "--", "web"] => Some(PUBLISHED),
        ["--network", "lab", "--", "client"] => Some(CLIENT),
        _ => None,
    }
}
pub fn enabled(mode: &str) -> bool {
    matches!(mode, WEB | PUBLISHED | CLIENT | DB | FRONT | REDIS | NGINX)
}
pub fn workload<'a>(name: &'a str, mode: &str) -> &'a str {
    match mode {
        WEB | PUBLISHED => "lab-web",
        CLIENT => "lab-client",
        _ => name,
    }
}

#[derive(Default)]
pub struct Network(
    RefCell<Option<Lease>>,
    RefCell<lan::Lan>,
    RefCell<std::collections::BTreeMap<String, lan::Lan>>,
);
pub enum Pending {
    Fixed(Lease),
    Application(lan::Endpoint),
}
pub struct Lease {
    owner: String,
    reservation: Option<TcpListener>,
    helper: Option<Child>,
    inode: u64,
    counter: bool,
    proxy: Option<(String, Child)>,
}
impl Drop for Lease {
    fn drop(&mut self) {
        self.stop_proxy();
        if let Some(mut child) = self.helper.take() {
            let _ = child.kill();
            let _ = child.wait();
        }
    }
}

impl Lease {
    fn stop_proxy(&mut self) {
        if let Some((_, mut child)) = self.proxy.take() {
            let _ = child.kill();
            let _ = child.wait();
        }
    }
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
            REDIS => "redis",
            NGINX => "nginx",
            DB => "counter-db",
            FRONT => "counter-web",
            CLIENT => "client",
            WEB => "web",
            PUBLISHED => "published",
            _ => anyhow::bail!("invalid network role"),
        };
        cmd.args([role, &i.id, &fields["pid"], &fields["start"]]);
        cmd.stdin(Stdio::null());
        let frontend = matches!(i.profile.as_str(), FRONT | NGINX);
        if frontend || i.profile == CLIENT {
            ensure!(self.counter == frontend && self.active());
            let pid = self.helper.as_ref().context("missing helper")?.id();
            cmd.arg(pid.to_string()).arg(self.inode.to_string());
        } else {
            ensure!(self.owner == i.id && self.helper.is_none());
            cmd.args(["0", "0"]);
        }
        if i.profile == CLIENT {
            ensure!(
                cmd.status()?.success() && self.active(),
                "peer attachment failed"
            );
        } else {
            if frontend || i.profile == PUBLISHED {
                let listener = self.reservation.take().context("missing reservation")?;
                ensure!(listener.local_addr()?.to_string() == LOCAL);
                cmd.stdin(Stdio::from(OwnedFd::from(listener)));
            }
            let mut child = cmd.stdout(Stdio::piped()).spawn()?;
            let output = child.stdout.take().context("helper stdout")?;
            if frontend {
                self.proxy = Some((i.id.clone(), child));
            } else {
                self.helper = Some(child);
            }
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
            let inode: u64 = line.trim().parse().context("missing bridge identity")?;
            if frontend {
                ensure!(inode == self.inode);
            } else {
                self.inode = inode;
            }
            ensure!(self.active());
        }
        record(i, fields, self.inode)
    }
}
pub(super) fn record(i: &Intent, fields: &host::Fields, inode: u64) -> Result<()> {
    // The workload is still gated. Capture namespace identity before
    // a short-lived client can exit and its PID can be reused.
    let namespace = |pid: &str, kind: &str| -> Result<u64> {
        Ok(fs::metadata(format!("/proc/{pid}/ns/{kind}"))?.ino())
    };
    let pid = &fields["pid"];
    let mut proof = json!({"bridge":inode,"generation":i.network});
    for kind in ["net", "mnt", "pid"] {
        let actual = namespace(pid, kind)?;
        ensure!(actual != namespace("self", kind)?);
        proof[kind] = json!(actual);
    }
    ensure!(proof["net"] != inode);
    host::live(i, fields, true)?;
    host::publish(&i.dir(), "verified-network", &proof.to_string())?;
    Ok(())
}
impl Network {
    pub fn install_project(&self, leases: lan::Lan) {
        self.2
            .borrow_mut()
            .insert(leases.project.clone().expect("project generation"), leases);
    }
    pub fn release_project(&self, generation: &str) {
        self.2.borrow_mut().remove(generation);
    }
    pub fn owns_project(&self, generation: &str) -> bool {
        self.2.borrow().contains_key(generation)
    }
    fn lan<T>(&self, generation: Option<&str>, f: impl FnOnce(&mut lan::Lan) -> T) -> T {
        if let Some(l) = generation.and_then(|g| self.2.borrow().contains_key(g).then_some(g)) {
            return f(self.2.borrow_mut().get_mut(l).unwrap());
        }
        f(&mut self.1.borrow_mut())
    }
    pub fn reserved(&self, i: &Intent) -> bool {
        self.lan(i.network.as_deref(), |lan| lan.owns(i))
    }
    pub fn reserve(&self, i: &mut Intent) -> Result<Option<Pending>> {
        if i.options.network.is_some() {
            return Ok(Some(Pending::Application(
                self.lan(i.network.clone().as_deref(), |l| l.reserve(i))?,
            )));
        }
        match i.profile.as_str() {
            WEB | PUBLISHED | DB | REDIS => {
                ensure!(self.0.borrow().is_none(), "network already owned");
                let reservation = if matches!(i.profile.as_str(), PUBLISHED | DB | REDIS) {
                    Some(TcpListener::bind(LOCAL)?)
                } else {
                    None
                };
                i.network = Some(i.id.clone());
                Ok(Some(Pending::Fixed(Lease {
                    owner: i.id.clone(),
                    reservation,
                    helper: None,
                    inode: 0,
                    counter: matches!(i.profile.as_str(), DB | REDIS),
                    proxy: None,
                })))
            }
            CLIENT | FRONT | NGINX => {
                let mut state = self.0.borrow_mut();
                let lease = state.as_mut().context("no web service")?;
                ensure!(
                    lease.counter == matches!(i.profile.as_str(), FRONT | NGINX) && lease.active(),
                    "service unavailable"
                );
                if i.profile == NGINX && lease.reservation.is_none() {
                    ensure!(lease.proxy.is_none(), "web still attached");
                    lease.reservation = Some(TcpListener::bind(LOCAL)?);
                }
                i.network = Some(lease.owner.clone());
                Ok(None)
            }
            _ => Ok(None),
        }
    }
    pub fn commit(&self, lease: Option<Pending>) {
        match lease {
            Some(Pending::Fixed(l)) => *self.0.borrow_mut() = Some(l),
            Some(Pending::Application(m)) => self.lan(Some(&m.generation.clone()), |l| l.commit(m)),
            None => (),
        }
    }
    pub fn withdraw(&self, id: &str) {
        self.1.borrow_mut().withdraw(id);
        for lan in self.2.borrow_mut().values_mut() {
            lan.withdraw(id);
        }
        let mut state = self.0.borrow_mut();
        if state.as_ref().is_some_and(|lease| lease.owner == id) {
            state.take();
        } else if let Some(lease) = state.as_mut() {
            if lease.proxy.as_ref().is_some_and(|(owner, _)| owner == id) {
                lease.stop_proxy();
            }
        }
    }
    pub fn hold(&self, i: &Intent) -> Result<()> {
        self.lan(i.network.as_deref(), |l| l.hold(i))
    }
    pub fn promote(&self, i: &Intent, f: &host::Fields) -> Result<()> {
        self.lan(i.network.as_deref(), |l| l.promote(i, f))
    }
    pub fn attach(&self, i: &Intent, fields: &host::Fields) -> Result<()> {
        if i.options.network.is_some() {
            return self.lan(i.network.as_deref(), |l| l.attach(i, fields));
        }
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
        if i.options.network.is_some() {
            return self.lan(i.network.as_deref(), |l| l.active(i)).is_none();
        }
        enabled(&i.profile)
            && !self.0.borrow_mut().as_mut().is_some_and(|lease| {
                Some(&lease.owner) == i.network.as_ref()
                    && lease.active()
                    && (!matches!(i.profile.as_str(), FRONT | NGINX)
                        || lease.proxy.as_mut().is_some_and(|(owner, proc)| {
                            *owner == i.id && matches!(proc.try_wait(), Ok(None))
                        }))
            })
    }
    pub fn inspect(&self, i: &Intent, view: &mut Value) {
        if let Some(name) = &i.options.network {
            let address = if view["phase"] == "running" {
                self.lan(i.network.as_deref(), |l| l.active(i))
            } else {
                None
            };
            let pending = self.lan(i.network.as_deref(), |l| l.pending(i));
            let address = address.filter(|_| !pending);
            let links = lan::links(i);
            // The declaration remains visible when its helpers are gone. Only
            // expose observed bindings while the current invocation owns them.
            let mut bindings = Vec::new();
            if let (Some(address), Some(links)) = (address, links) {
                if let Some((_, slot)) = address.rsplit_once('.') {
                    for network in links.networks.keys() {
                        bindings.push(json!({"kind":"internal","segment":network,
                            "id":digest(format!("{}-net-{network}",i.id)),
                            "address":format!("10.42.{network}.{slot}")}));
                    }
                    for (host, target) in &links.ports {
                        bindings.push(json!({"kind":"loopback","protocol":"tcp",
                            "id":digest(format!("{}-tcp-{host}",i.id)),
                            "address":"127.0.0.1","port":host,"target":target}));
                    }
                }
            }
            view["network"] = json!({"bindings":bindings,"attachments":links.map(|l|&l.networks),"publications":links.map(|l|&l.ports),"name":name,"alias":i.options.name,"generation":i.network,
                "address":address,"attached":address.is_some(),"requested":i.options.publish,
                "published":address.and(i.options.publish.as_ref()).map(|_|LOCAL)});
            return;
        }
        if let Some(owner) = &i.network {
            let web = i.id == *owner;
            let counter = matches!(i.profile.as_str(), DB | FRONT);
            let servers = matches!(i.profile.as_str(), REDIS | NGINX);
            let requested = matches!(i.profile.as_str(), PUBLISHED | FRONT | NGINX);
            let active = view["phase"] == "running" && !self.lost(i);
            view["network"] = json!({
                "name":if servers{"servers_default"}else if counter{"counter_default"}else{"lab"},"generation":owner,
                "role":match i.profile.as_str(){REDIS=>"redis",NGINX=>"nginx",DB=>"db",FRONT=>"web",CLIENT=>"client",_=>"web"},
                "address":if web{"10.42.0.2"}else{"10.42.0.3"},
                "peer":if servers{"redis:6379"}else if counter{"db:7070"}else{"web:8080"},"requested":requested.then_some(LOCAL),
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
