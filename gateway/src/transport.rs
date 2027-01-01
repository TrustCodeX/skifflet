//! Only fixed GETs to configured numeric addresses. No DNS or redirects.
use crate::{hex, Peer};
use anyhow::{ensure, Context, Result};
use serde::{Deserialize, Serialize};
use std::{path::Path, sync::Arc, time::Duration};
use tokio::{
    io::{AsyncRead, AsyncReadExt, AsyncWriteExt},
    net::TcpStream,
    time::timeout,
};
use tokio_rustls::{
    rustls::{
        pki_types::{pem::PemObject, CertificateDer, PrivateKeyDer, ServerName},
        version::TLS13,
        ClientConfig, RootCertStore,
    },
    TlsConnector,
};

pub struct Client {
    tls: TlsConnector,
    pins: Vec<CertificateDer<'static>>,
}

impl Client {
    pub fn load(dir: &Path) -> Result<Self> {
        let pins =
            CertificateDer::pem_file_iter(dir.join("peers.crt"))?.collect::<Result<Vec<_>, _>>()?;
        ensure!(
            pins.len() == 2 && pins[0] != pins[1],
            "expected two distinct relay certificates"
        );
        let mut trust = RootCertStore::empty();
        for cert in &pins {
            trust.add(cert.clone())?;
        }
        let chain = CertificateDer::pem_file_iter(dir.join("identity.crt"))?
            .collect::<Result<Vec<_>, _>>()?;
        let key = PrivateKeyDer::from_pem_file(dir.join("identity.key"))?;
        let config = ClientConfig::builder_with_provider(Arc::new(
            tokio_rustls::rustls::crypto::aws_lc_rs::default_provider(),
        ))
        .with_protocol_versions(&[&TLS13])?
        .with_root_certificates(trust)
        .with_client_auth_cert(chain, key)?;
        Ok(Self {
            tls: Arc::new(config).into(),
            pins,
        })
    }
    pub async fn get(&self, peer: &Peer, path: &str) -> Result<Vec<u8>> {
        timeout(Duration::from_millis(2500), self.fetch(peer, path)).await?
    }

    async fn fetch(&self, peer: &Peer, path: &str) -> Result<Vec<u8>> {
        ensure!(
            matches!(path, "/catalog" | "/pulse" | "/health")
                || (cfg!(feature = "static-lab") && path == "/site")
        );
        let stream = TcpStream::connect(peer.address).await?;
        let mut conn = self
            .tls
            .connect(ServerName::try_from(peer.name.clone())?, stream)
            .await?;
        let leaf = conn
            .get_ref()
            .1
            .peer_certificates()
            .and_then(|c| c.first())
            .context("missing identity")?;
        ensure!(self.pins.contains(leaf));
        conn.write_all(
            format!("GET {path} HTTP/1.0\r\nHost: pulse\r\nConnection: close\r\n\r\n").as_bytes(),
        )
        .await?;
        let (head, mut body) = header(&mut conn).await?;
        let mut fields = [httparse::EMPTY_HEADER; 24];
        let mut response = httparse::Response::new(&mut fields);
        ensure!(response.parse(&head)?.is_complete() && response.code == Some(200));
        let mut length = None;
        for h in response.headers.iter() {
            ensure!(!h.name.eq_ignore_ascii_case("transfer-encoding"));
            if h.name.eq_ignore_ascii_case("content-length") {
                ensure!(length.is_none() && h.value.iter().all(u8::is_ascii_digit));
                length = Some(std::str::from_utf8(h.value)?.parse::<usize>()?);
            }
        }
        let n = length.context("missing response length")?;
        ensure!(n > 0 && body.len() <= n && n <= if path == "/catalog" { 2048 } else { 512 });
        let prefix = body.len();
        body.resize(n, 0);
        conn.read_exact(&mut body[prefix..]).await?;
        Ok(body)
    }
    pub async fn payload(&self, peer: &Peer, path: &str) -> Result<Vec<u8>> {
        let body = self.get(peer, path).await?;
        let data: Payload = serde_json::from_slice(&body)?;
        ensure!(
            data.node == peer.host && hex(&data.color, 6) && data.count >= 0 && data.uptime >= 0
        );
        Ok(serde_json::to_vec(&data)?)
    }
}

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct Payload {
    node: String,
    count: i64,
    uptime: i64,
    color: String,
}

async fn header(stream: &mut (impl AsyncRead + Unpin)) -> Result<(Vec<u8>, Vec<u8>)> {
    let mut bytes = Vec::new();
    let mut buf = [0u8; 1024];
    loop {
        let n = stream.read(&mut buf).await?;
        ensure!(n > 0);
        bytes.extend_from_slice(&buf[..n]);
        if let Some(i) = bytes.windows(4).position(|w| w == b"\r\n\r\n") {
            ensure!(i + 4 <= 2048);
            let rest = bytes.split_off(i + 4);
            return Ok((bytes, rest));
        }
        ensure!(bytes.len() < 2048);
    }
}

pub async fn request(stream: &mut (impl AsyncRead + Unpin)) -> Result<String> {
    let (head, body) = header(stream).await?;
    ensure!(body.is_empty());
    let mut fields = [httparse::EMPTY_HEADER; 24];
    let mut req = httparse::Request::new(&mut fields);
    ensure!(req.parse(&head)?.is_complete() && req.method == Some("GET"));
    for h in req.headers.iter() {
        ensure!(
            !h.name.eq_ignore_ascii_case("transfer-encoding")
                && !h.name.eq_ignore_ascii_case("content-length")
        );
    }
    Ok(req.path.context("missing path")?.to_owned())
}

#[cfg(feature = "static-lab")]
pub fn site(bytes: &[u8], peer: &Peer, expected: Option<&str>) -> Result<Vec<u8>> {
    #[derive(Serialize, Deserialize)]
    #[serde(deny_unknown_fields)]
    struct Site {
        node: String,
        instance: String,
        body: String,
    }
    let data: Site = serde_json::from_slice(bytes)?;
    ensure!(
        data.node == peer.host
            && Some(data.instance.as_str()) == expected
            && data.body == "a-static"
    );
    Ok(serde_json::to_vec(&data)?)
}
