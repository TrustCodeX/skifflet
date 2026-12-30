//! Controller-local application leases. Only commit reservations after SQLite commits.
use super::*;
use crate::{
    engine::Intent,
    network::{HELPER, LOCAL},
};
use std::{
    io::{BufRead, BufReader, Write},
    net::TcpListener,
    os::fd::{AsRawFd, OwnedFd},
    process::{Child, Command, Stdio},
};

const ADDRESSES: [&str; 6] = [
    "10.42.0.2",
    "10.42.0.3",
    "10.42.0.4",
    "10.42.0.5",
    "10.42.0.6",
    "10.42.0.7",
];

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
    reservation: Option<TcpListener>,
    helper: Option<Helper>,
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
        let address = ADDRESSES
            .into_iter()
            .find(|a| !self.members.iter().any(|m| m.address == *a))
            .context("private network full")?;
        let generation = self.members.first().map_or_else(
            || self.project.clone().unwrap_or_else(|| i.id.clone()),
            |m| m.generation.clone(),
        );
        let reservation = i
            .options
            .target()?
            .map(|_| TcpListener::bind(LOCAL))
            .transpose()?;
        i.network = Some(generation.clone());
        Ok(Endpoint {
            id: i.id.clone(),
            label,
            address,
            generation,
            reservation,
            helper: None,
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
        (dns.alive() && ep.helper.as_mut()?.alive()).then_some(ep.address)
    }
    pub fn attach(&mut self, i: &Intent, f: &host::Fields) -> Result<()> {
        let ep = self
            .members
            .iter_mut()
            .find(|m| m.id == i.id && Some(&m.generation) == i.network.as_ref())
            .context("private lease lost")?;
        ensure!(ep.helper.is_none());
        if self.resolver.is_none() {
            self.resolver = Some(Helper::start(&["resolver"], Stdio::piped())?);
        }
        let (dns, inode) = self.resolver.as_mut().unwrap();
        ensure!(dns.alive());
        let port = i.options.target()?.unwrap_or(0);
        let input = match ep.reservation.take() {
            Some(socket) => {
                ensure!(port != 0 && socket.local_addr()?.to_string() == LOCAL);
                Stdio::from(OwnedFd::from(socket))
            }
            None => {
                ensure!(port == 0);
                Stdio::null()
            }
        };
        let (mut helper, actual) = Helper::start(
            &[
                &i.id,
                &f["pid"],
                &f["start"],
                &dns.0.id().to_string(),
                &inode.to_string(),
                ep.address,
                &port.to_string(),
            ],
            input,
        )?;
        ensure!(actual == *inode);
        host::live(i, f, true)?;
        writeln!(
            dns.0.stdin.as_mut().context("missing registration pipe")?,
            "{} {} {} {}",
            ep.label,
            ep.address,
            helper.0.id(),
            f["pid"]
        )?;
        ensure!(dns.ack()? == actual && dns.alive() && helper.alive());
        network::record(i, f, actual)?;
        ep.helper = Some(helper);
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
