mod catalog;
mod transport;

use anyhow::{ensure, Context, Result};
use catalog::{Now, Pool};
use serde::Deserialize;
use serde_json::{json, Value};
use std::{
    env,
    net::{Ipv4Addr, SocketAddrV4},
    path::PathBuf,
    sync::{Arc, Mutex},
    time::{Duration, Instant},
};
use tokio::{
    io::AsyncWriteExt,
    net::{TcpListener, TcpStream},
    sync::{Mutex as Gate, Semaphore},
    time::{sleep, timeout},
};
use tokio_rustls::rustls::pki_types::ServerName;
use transport::Client;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Peer {
    host: String,
    address: SocketAddrV4,
    name: String,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Config {
    listen: SocketAddrV4,
    route: String,
    service: String,
    interface: String,
    image: String,
    peers: [Peer; 2],
    #[cfg(feature = "static-lab")]
    site_revision: Option<String>,
}

#[cfg(feature = "static-lab")]
const SITE_IMAGE: &str =
    "fixture/site@sha256:65f78922c04336e460bdcba47ce21b7141b5664d66b5a85e81821cc2dfef466a";

fn hex(s: &str, len: usize) -> bool {
    s.len() == len
        && s.bytes()
            .all(|c| c.is_ascii_hexdigit() && !c.is_ascii_uppercase())
}

impl Config {
    fn validate(&self) -> Result<()> {
        ensure!(self.listen.ip() == &Ipv4Addr::LOCALHOST && self.listen.port() >= 1024);
        ensure!(self.interface == "http");
        ensure!(
            self.route.starts_with('/')
                && (2..=64).contains(&self.route.len())
                && self.route[1..]
                    .bytes()
                    .all(|c| c.is_ascii_lowercase() || c == b'-')
                && !matches!(
                    self.route.as_str(),
                    "/health" | "/metrics" | "/status" | "/catalog"
                )
        );
        match self.service.as_str() {
            "pulse" => {
                #[cfg(feature = "static-lab")]
                ensure!(self.site_revision.is_none());
                ensure!(self
                    .image
                    .strip_prefix("fixture/http@sha256:")
                    .is_some_and(|s| hex(s, 64)));
            }
            #[cfg(feature = "static-lab")]
            "web" => {
                ensure!(
                    self.route == "/site"
                        && self.site_revision.as_ref().is_some_and(|r| hex(r, 64))
                );
                ensure!(self.image == SITE_IMAGE);
                ensure!(self
                    .peers
                    .iter()
                    .all(|peer| peer.address.ip() == &Ipv4Addr::LOCALHOST));
            }
            _ => anyhow::bail!("unsupported service"),
        }
        let [a, b] = &self.peers;
        ensure!(
            a.host == "A"
                && b.host == "B"
                && a.address != b.address
                && !a.name.eq_ignore_ascii_case(&b.name)
        );
        for peer in &self.peers {
            let ip = peer.address.ip();
            let [first, second, ..] = ip.octets();
            ensure!(
                (*ip == Ipv4Addr::LOCALHOST
                    || ip.is_private()
                    || (first == 100 && (64..128).contains(&second)))
                    && peer.address.port() >= 1024
                    && peer.address != self.listen
            );
            ensure!(
                !peer.name.ends_with('.')
                    && matches!(
                        ServerName::try_from(peer.name.as_str())?,
                        ServerName::DnsName(_)
                    )
            );
        }
        Ok(())
    }
}

struct Gateway {
    config: Config,
    client: Client,
    pool: Mutex<Pool>,
    gates: [Gate<()>; 2],
    start: Instant,
}

impl Gateway {
    fn now(&self) -> Now {
        Now::since(self.start)
    }
    async fn read_peer(&self, idx: usize, path: &str) -> Result<Vec<u8>> {
        let peer = &self.config.peers[idx];
        #[cfg(feature = "static-lab")]
        if self.config.service == "web" {
            let body = self
                .client
                .get(peer, if path == "/health" { path } else { "/site" })
                .await?;
            let pool = self.pool.lock().unwrap();
            return transport::site(&body, peer, pool.nodes[idx].instance());
        }
        self.client.payload(peer, path).await
    }

    async fn watch(self: Arc<Self>, idx: usize) {
        let peer = &self.config.peers[idx];
        loop {
            {
                let _guard = self.gates[idx].lock().await;
                let input = self
                    .client
                    .get(peer, "/catalog")
                    .await
                    .and_then(|raw| Ok(serde_json::from_slice(&raw)?));
                let probe = self
                    .pool
                    .lock()
                    .unwrap()
                    .observe(idx, &self.config, input, self.now());
                if probe {
                    let start = Instant::now();
                    let ok = self.read_peer(idx, "/health").await.is_ok();
                    self.pool.lock().unwrap().nodes[idx].probe(
                        self.now(),
                        ok,
                        start.elapsed().as_millis() as u64,
                    );
                }
            }
            sleep(Duration::from_secs(5)).await;
        }
    }

    fn inventory(&self, detail: bool) -> Value {
        let p = self.pool.lock().unwrap();
        let now = self.now();
        let mut nodes = serde_json::Map::new();
        let mut eligible = Vec::new();
        for (node, peer) in p.nodes.iter().zip(&self.config.peers) {
            let row = node.status(now);
            if node.available(now) {
                eligible.push(&peer.host);
            }
            nodes.insert(peer.host.clone(),if detail{row}else{json!({"membership":row["membership"],"eligible":row["eligible"],"instance":row["instance"],"revision":row["revision"]})});
        }
        if detail {
            json!({"nodes":nodes,"retries":p.retries,"unavailable":p.unavailable})
        } else {
            json!({"service":self.config.service,"interface":self.config.interface,"revision":p.revision,"sources":nodes,"eligible":eligible})
        }
    }

    fn metrics(&self) -> String {
        use std::fmt::Write;
        let p = self.pool.lock().unwrap();
        let mut out = String::new();
        let now = self.now();
        for (n, peer) in p.nodes.iter().zip(&self.config.peers) {
            for (key, value) in [
                ("catalog_member", n.candidate(now) as u64),
                ("ha_healthy", n.available(now) as u64),
                ("ha_requests", n.requests),
                ("ha_errors", n.errors),
                ("ha_checks", n.checks),
                ("ha_failed_checks", n.failed_checks),
                ("ha_down_events", n.down_events),
                ("ha_last_ms", n.last_ms),
            ] {
                writeln!(out, "pulse_{key}{{node=\"{}\"}} {value}", peer.host).unwrap();
            }
        }
        writeln!(
            out,
            "pulse_ha_retries {}\npulse_ha_unavailable {}",
            p.retries, p.unavailable
        )
        .unwrap();
        out
    }

    async fn forward(&self, path: &str) -> (u16, Vec<u8>) {
        let order = {
            let mut p = self.pool.lock().unwrap();
            let now = self.now();
            let order = [p.next, 1 - p.next];
            let candidates: Vec<_> = order
                .into_iter()
                .filter(|&i| p.nodes[i].available(now))
                .collect();
            if let Some(&i) = candidates.first().filter(|_| path == "/pulse") {
                p.next = 1 - i;
            }
            candidates
        };
        let mut attempted = false;
        for i in order {
            let Ok(_guard) = timeout(Duration::from_millis(700), self.gates[i].lock()).await else {
                continue;
            };
            {
                let mut p = self.pool.lock().unwrap();
                if !p.nodes[i].available(self.now()) {
                    continue;
                }
                p.retries += u64::from(attempted);
                attempted = true;
            }
            let result = self.read_peer(i, path).await;
            let mut p = self.pool.lock().unwrap();
            let n = &mut p.nodes[i];
            if let Ok(data) = result {
                if n.available(self.now()) {
                    n.requests += 1;
                    return (200, data);
                }
            }
            n.errors += 1;
            n.withdraw();
        }
        self.pool.lock().unwrap().unavailable += 1;
        (503, br#"{"error":"no healthy replica"}"#.to_vec())
    }

    async fn serve(&self, mut socket: TcpStream) -> Result<()> {
        let path = timeout(Duration::from_secs(1), transport::request(&mut socket)).await?;
        let plain = matches!(path.as_deref(), Ok("/metrics"));
        let (code, body) = match path.as_deref() {
            Ok("/metrics") => (200, self.metrics().into_bytes()),
            Ok("/status") | Ok("/catalog") => (
                200,
                serde_json::to_vec(&self.inventory(path.as_deref().ok() == Some("/status")))?,
            ),
            Ok("/health") => self.forward("/health").await,
            Ok(p) if p == self.config.route => self.forward("/pulse").await,
            Ok(_) => (404, b"{}".to_vec()),
            Err(_) => (400, b"{}".to_vec()),
        };
        let reason = match code {
            200 => "OK",
            400 => "Bad Request",
            404 => "Not Found",
            _ => "Service Unavailable",
        };
        let content = if plain {
            "text/plain; version=0.0.4"
        } else {
            "application/json"
        };
        let header=format!("HTTP/1.0 {code} {reason}\r\nContent-Type: {content}\r\nContent-Length: {}\r\nConnection: close\r\nCache-Control: no-store\r\n\r\n",body.len());
        socket.write_all(header.as_bytes()).await?;
        socket.write_all(&body).await?;
        Ok(())
    }
}

#[tokio::main(flavor = "current_thread")]
async fn main() -> Result<()> {
    if env::args_os().nth(1).as_deref() == Some("--version".as_ref()) {
        println!("skifflet-gateway {}", env!("CARGO_PKG_VERSION"));
        return Ok(());
    }
    ensure!(env::args_os().len() == 1, "unexpected arguments");
    let dir = PathBuf::from(
        env::var_os("CREDENTIALS_DIRECTORY").context("missing credentials directory")?,
    );
    let raw = std::fs::read(dir.join("gateway.json"))?;
    ensure!(raw.len() <= 4096);
    let config: Config = serde_json::from_slice(&raw)?;
    config.validate()?;
    let client = Client::load(&dir)?;
    let socket = TcpListener::bind(config.listen).await?;
    let gateway = Arc::new(Gateway {
        config,
        client,
        pool: Mutex::default(),
        gates: Default::default(),
        start: Instant::now(),
    });
    for i in 0..2 {
        tokio::spawn(gateway.clone().watch(i));
    }
    let slots = Arc::new(Semaphore::new(32));
    loop {
        let (tcp, addr) = socket.accept().await?;
        if addr.ip() != Ipv4Addr::LOCALHOST {
            continue;
        }
        let Ok(permit) = slots.clone().try_acquire_owned() else {
            continue;
        };
        let api = gateway.clone();
        tokio::spawn(async move {
            let _permit = permit;
            let _ = timeout(Duration::from_secs(8), api.serve(tcp)).await;
        });
    }
}
