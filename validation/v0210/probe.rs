//! Fixture-only executable. Nginx uses the resolver supplied to its container.
use std::{
    fs,
    io::{Read, Write},
    net::{IpAddr, TcpStream, ToSocketAddrs},
    os::unix::process::CommandExt,
    process::Command,
    time::Duration,
};

fn main() {
    match std::env::args().nth(1).as_deref() {
        Some("proxy") => {
            let resolv = fs::read_to_string("/etc/resolv.conf").unwrap();
            let dns: IpAddr = resolv
                .lines()
                .find_map(|l| {
                    let mut words = l.split_whitespace();
                    if words.next()? != "nameserver" {
                        return None;
                    }
                    words.next()?.parse().ok()
                })
                .unwrap();
            assert!(dns.is_ipv4());
            let text = include_str!("nginx.conf").replace("RESOLVER_IP", &dns.to_string());
            fs::write("/scratch/site.conf", text).unwrap();
            panic!(
                "{}",
                Command::new("/usr/sbin/nginx")
                    .args([
                        "-p",
                        "/scratch/",
                        "-c",
                        "/scratch/site.conf",
                        "-e",
                        "stderr"
                    ])
                    .exec()
            );
        }
        Some(name @ ("http" | "edge")) => {
            if name == "edge" {
                assert!(("db", 5432)
                    .to_socket_addrs()
                    .map_or(true, |mut r| r.next().is_none()));
            }
            let mut s = TcpStream::connect("127.0.0.1:8080").unwrap();
            s.set_read_timeout(Some(Duration::from_secs(1))).unwrap();
            s.write_all(b"GET /health HTTP/1.0\r\nHost: localhost\r\nConnection: close\r\n\r\n")
                .unwrap();
            let mut head = [0u8; 13];
            s.read_exact(&mut head).unwrap();
            assert!(head.starts_with(b"HTTP/1.") && &head[8..] == b" 200 ");
        }
        _ => panic!("unknown fixture operation"),
    }
}
