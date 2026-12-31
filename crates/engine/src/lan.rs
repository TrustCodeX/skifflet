//! Controller-local application leases. Only commit reservations after SQLite commits.
use super::*;
use crate::{engine::Intent, network::HELPER};
use std::{
    io::{BufRead, BufReader, Write},
    net::TcpListener,
    os::fd::{AsRawFd, OwnedFd},
    process::{Child, Command, Stdio},
};

const ADDRESSES: [&str; 12] = [
    "10.42.0.2",
    "10.42.0.3",
    "10.42.0.4",
    "10.42.0.5",
    "10.42.0.6",
    "10.42.0.7",
    "10.42.1.2",
    "10.42.1.3",
    "10.42.1.4",
    "10.42.1.5",
    "10.42.1.6",
    "10.42.1.7",
];

pub fn links(i: &Intent) -> Option<&api::Links> {
    i.job_links
        .as_ref()
        .or_else(|| Some(&i.process.as_ref()?.recipe.as_ref()?.links))
}
struct Helper(Child);
impl Drop for Helper {
    fn drop(&mut self) {
        let _ = self.0.kill();
        let _ = self.0.wait();
    }
}
impl Helper {
    fn alive(&mut self) -> bool {
        matches!(self.0.try_wait(), Ok(None))
    }
    fn start(args: &[&str], input: Stdio) -> Result<(Self, u64)> {
        let mut child = Self(
            Command::new("/usr/bin/python3")
                .env_clear()
                .env("LC_ALL", "C")
                // Only a pilot build can opt in. Never inherit the caller's environment.
                .env(
                    "SKIFFLET_PILOT_NETNS",
                    if cfg!(feature = "pilot-private-netns") {
                        "1"
                    } else {
                        "0"
                    },
                )
                .args(["-IBu", "-c", HELPER, "application"])
                .args(args)
                .stdin(input)
                .stdout(Stdio::piped())
                .spawn()?,
        );
        let inode = child.ack()?;
        ensure!(inode != 0 && child.alive());
        Ok((child, inode))
    }
    fn ack(&mut self) -> Result<u64> {
        let pipe = self.0.stdout.as_mut().context("missing helper output")?;
        let mut fd = libc::pollfd {
            fd: pipe.as_raw_fd(),
            events: libc::POLLIN,
            revents: 0,
        };
        // SAFETY: the borrowed pipe stays open for this single descriptor poll.
        ensure!(
            unsafe { libc::poll(&mut fd, 1, 1600) } == 1,
            "private network helper timeout"
        );
        let mut line = String::new();
        BufReader::new(pipe).read_line(&mut line)?;
        Ok(line.trim().parse()?)
    }
}
pub struct Endpoint {
    id: String,
    label: String,
    address: &'static str,
    pub(super) generation: String,
    slot: u8,
    links: api::Links,
    reservations: Vec<(TcpListener, u16)>,
    helpers: Vec<Helper>,
    pending: bool,
}
#[derive(Default)]
pub struct Lan {
    pub project: Option<String>,
    members: Vec<Endpoint>,
    resolver: Option<(Helper, u64)>,
}
impl Lan {
    pub fn reserve(&self, i: &mut Intent) -> Result<Endpoint> {
        let label = i.options.name.clone().context("missing label")?;
        ensure!(
            !self.members.iter().any(|m| m.label == label),
            "name already registered"
        );
        let slot = (2..=7)
            .find(|a| !self.members.iter().any(|m| m.slot == *a))
            .context("private network full")?;
        let links = match links(i) {
            Some(l) => l.clone(),
            None => api::Links {
                networks: [(0, vec![label.clone()])].into(),
                ports: i
                    .options
                    .target()?
                    .map(|p| (18080, p))
                    .into_iter()
                    .collect(),
            },
        };
        let segment = *links.networks.keys().next().context("missing network")?;
        ensure!(segment <= 1);
        let address = ADDRESSES[usize::from(segment) * 6 + usize::from(slot - 2)];
        let generation = self.members.first().map_or_else(
            || self.project.clone().unwrap_or_else(|| i.id.clone()),
            |m| m.generation.clone(),
        );
        let mut reservations = vec![];
        for (&host, &target) in &links.ports {
            reservations.push((
                TcpListener::bind((std::net::Ipv4Addr::LOCALHOST, host))?,
                target,
            ));
        }
        i.network = Some(generation.clone());
        Ok(Endpoint {
            id: i.id.clone(),
            label,
            address,
            generation,
            slot,
            links,
            reservations,
            helpers: vec![],
            pending: false,
        })
    }
    pub fn owns(&self, i: &Intent) -> bool {
        self.members
            .iter()
            .any(|m| m.id == i.id && Some(&m.generation) == i.network.as_ref())
    }
    pub fn commit(&mut self, m: Endpoint) {
        self.members.push(m)
    }
    pub fn withdraw(&mut self, id: &str) {
        self.members.retain(|m| m.id != id);
        if self.members.is_empty() {
            self.resolver.take();
        }
    }
    pub fn active(&mut self, i: &Intent) -> Option<&'static str> {
        let (dns, _) = self.resolver.as_mut()?;
        let ep = self
            .members
            .iter_mut()
            .find(|m| m.id == i.id && Some(&m.generation) == i.network.as_ref())?;
        (dns.alive() && !ep.helpers.is_empty() && ep.helpers.iter_mut().all(Helper::alive))
            .then_some(ep.address)
    }
    pub fn pending(&self, i: &Intent) -> bool {
        self.members.iter().any(|m| m.id == i.id && m.pending)
    }
    pub fn hold(&mut self, i: &Intent) -> Result<()> {
        let ep = self
            .members
            .iter_mut()
            .find(|m| m.id == i.id)
            .context("lost route")?;
        ensure!(ep.helpers.is_empty());
        ep.pending = true;
        Ok(())
    }
    pub fn promote(&mut self, i: &Intent, f: &host::Fields) -> Result<()> {
        let ep = self
            .members
            .iter_mut()
            .find(|m| m.id == i.id && m.pending)
            .context("lost staged endpoint")?;
        let (dns, inode) = self.resolver.as_mut().context("lost resolver")?;
        ensure!(dns.alive() && !ep.helpers.is_empty() && ep.helpers.iter_mut().all(Helper::alive));
        host::live(i, f, false)?;
        for (socket, target) in ep.reservations.drain(..) {
            let host = socket.local_addr()?.port();
            ensure!(ep.links.ports.get(&host) == Some(&target));
            let (helper, actual) = Helper::start(
                &[
                    &i.id,
                    &f["pid"],
                    &f["start"],
                    &dns.0.id().to_string(),
                    &inode.to_string(),
                    ep.address,
                    &target.to_string(),
                    &host.to_string(),
                    "",
                ],
                Stdio::from(OwnedFd::from(socket)),
            )?;
            ensure!(actual == *inode);
            ep.helpers.push(helper);
        }
        writeln!(
            dns.0.stdin.as_mut().context("missing registration pipe")?,
            "activate {} {}",
            ep.slot,
            ep.helpers[0].0.id()
        )?;
        ensure!(dns.ack()? == *inode && dns.alive());
        host::live(i, f, false)?;
        ep.pending = false;
        Ok(())
    }
    pub fn attach(&mut self, i: &Intent, f: &host::Fields) -> Result<()> {
        let ep = self
            .members
            .iter_mut()
            .find(|m| m.id == i.id && Some(&m.generation) == i.network.as_ref())
            .context("private lease lost")?;
        ensure!(ep.helpers.is_empty());
        if self.resolver.is_none() {
            self.resolver = Some(Helper::start(&["resolver"], Stdio::piped())?);
        }
        let (dns, inode) = self.resolver.as_mut().unwrap();
        ensure!(dns.alive());
        // A single helper creates the links. Each extra listener has a separate
        // unprivileged relay and watches both the resolver and the workload.
        let registration = serde_json::to_string(&ep.links.networks)?;
        let mut helpers = Vec::new();
        let mut listeners = ep
            .reservations
            .drain(..if ep.pending { 0 } else { ep.reservations.len() });
        loop {
            let (input, host, target) = match listeners.next() {
                Some((socket, target)) => {
                    let host = socket.local_addr()?.port();
                    ensure!(ep.links.ports.get(&host) == Some(&target));
                    (Stdio::from(OwnedFd::from(socket)), host, target)
                }
                None if helpers.is_empty() => (Stdio::null(), 0, 0),
                None => break,
            };
            let (helper, actual) = Helper::start(
                &[
                    &i.id,
                    &f["pid"],
                    &f["start"],
                    &dns.0.id().to_string(),
                    &inode.to_string(),
                    ep.address,
                    &target.to_string(),
                    &host.to_string(),
                    if helpers.is_empty() {
                        &registration
                    } else {
                        ""
                    },
                ],
                input,
            )?;
            ensure!(actual == *inode);
            helpers.push(helper);
        }
        host::live(i, f, true)?;
        writeln!(
            dns.0.stdin.as_mut().context("missing registration pipe")?,
            "{} {} {} {} {}",
            u8::from(ep.pending),
            ep.slot,
            helpers[0].0.id(),
            f["pid"],
            registration
        )?;
        ensure!(dns.ack()? == *inode && dns.alive() && helpers.iter_mut().all(Helper::alive));
        network::record(i, f, *inode)?;
        ep.helpers = helpers;
        Ok(())
    }
}

pub fn configure(spec: &mut Value) {
    let rules = spec["linux"]["seccomp"]["syscalls"].as_array_mut().unwrap();
    rules.push(json!({"action":"SCMP_ACT_ALLOW","names":["bind","listen","connect","setsockopt","getsockopt","getsockname","getpeername","sendmmsg","recvmmsg"]}));
    // libc probes address families for AI_ADDRCONFIG. Report IPv6 as
    // unavailable without granting an IPv6 socket or creating a route.
    rules.push(
        json!({"action":"SCMP_ACT_ERRNO","errnoRet":libc::EAFNOSUPPORT,
        "names":["socket"],"args":[{"index":0,"op":"SCMP_CMP_EQ","value":libc::AF_INET6}]}),
    );
    for (kind, protocol) in [
        (libc::SOCK_STREAM, libc::IPPROTO_TCP),
        (libc::SOCK_DGRAM, libc::IPPROTO_UDP),
    ] {
        for proto in [0, protocol] {
            for flags in [
                0,
                libc::SOCK_NONBLOCK,
                libc::SOCK_CLOEXEC,
                libc::SOCK_NONBLOCK | libc::SOCK_CLOEXEC,
            ] {
                rules.push(json!({"action":"SCMP_ACT_ALLOW","names":["socket"],"args":[
                {"index":0,"op":"SCMP_CMP_EQ","value":libc::AF_INET},
                {"index":1,"op":"SCMP_CMP_EQ","value":kind|flags},
                {"index":2,"op":"SCMP_CMP_EQ","value":proto}]}));
            }
        }
    }
}
pub fn offline() -> bool {
    env::var_os("SKIFFLET_OFFLINE").as_deref() == Some(std::ffi::OsStr::new("1"))
}
