//! Finite streams. Never combine measurements from different invocations.
use super::*;
use api::inventory::{Entry, Messages, Sample, LOGS};
use resources::{name, timestamp};
use serde_json::Value;
use std::os::fd::AsRawFd;
use std::time::{SystemTime, UNIX_EPOCH};

pub(super) enum Mode {
    Fixed,
    Logs,
    Events(Snapshot),
    Stats(Box<Entry>),
}

fn frame(lines: &[String], tail: usize) -> Result<String> {
    let mut out = String::new();
    for line in &lines[lines.len().saturating_sub(tail)..] {
        // Only short, reviewed ASCII stdout records. The big-endian length
        // and all reserved bytes fit in single-byte UTF-8.
        ensure!(line.len() < 127 && line.bytes().all(|b| matches!(b, 32..=126)));
        out.push_str("\x01\0\0\0\0\0\0");
        out.push((line.len() + 1) as u8 as char);
        out.push_str(line);
        out.push('\n');
    }
    Ok(out)
}

pub(super) fn logs(instance: &str, tail: usize) -> Result<Reply> {
    let mut s = UnixStream::connect(LOGS)?;
    api::authenticate(&s)?;
    let records: Vec<Messages> =
        api::receive(&mut s, MAX, Instant::now() + Duration::from_secs(5))?;
    let record = records
        .iter()
        .find(|r| r.instance == instance)
        .context("stale logs")?;
    Ok(Reply(200, frame(&record.lines, tail)?, Mode::Logs))
}

fn cpu(s: &Sample) -> Value {
    json!({"cpu_usage":{"total_usage":s.cpu_ns},"system_cpu_usage":s.system_ns,"online_cpus":s.cpus})
}

fn pair(project: &str, old: &Entry, current: &Entry) -> Result<Value> {
    ensure!(current.id == old.id && current.details.instance == old.details.instance);
    let prev = old.details.sample.as_ref().context("missing baseline")?;
    let now = current
        .details
        .sample
        .as_ref()
        .context("missing counters")?;
    ensure!(
        now.timestamp > prev.timestamp
            && now.cpu_ns >= prev.cpu_ns
            && now.system_ns > prev.system_ns
            && now.cpus == prev.cpus
    );
    let mut data = json!({
        "read":timestamp(now.timestamp),"preread":timestamp(prev.timestamp),
        "id":current.id,"name":format!("/{}",name(project,current)),
        "cpu_stats":cpu(now),"precpu_stats":cpu(prev),
        "memory_stats":{"usage":now.memory,"limit":current.details.memory,
            "stats":{"inactive_file":now.inactive_file}},
        "pids_stats":{"current":now.tasks,"limit":current.details.pids},
        "networks":{"aggregate":{"rx_bytes":now.rx,"tx_bytes":now.tx}}
    });
    if let Some([read, write]) = now.block_bytes {
        data["blkio_stats"] = json!({"io_service_bytes_recursive":[{"op":"Read","value":read},{"op":"Write","value":write}]});
    }
    Ok(data)
}

fn next(old: &Entry) -> Result<(Entry, String)> {
    let s = snapshot()?;
    let current = s
        .entries
        .into_iter()
        .find(|r| r.id == old.id)
        .context("no longer present")?;
    let line = pair(&s.project, old, &current)?.to_string() + "\n";
    Ok((current, line))
}

pub(super) fn stats(old: &Entry, live: bool) -> Result<Reply> {
    ensure!(old.details.sample.is_some());
    std::thread::sleep(Duration::from_millis(250));
    let (now, line) = next(old)?;
    Ok(Reply(
        200,
        line,
        if live {
            Mode::Stats(Box::new(now))
        } else {
            Mode::Fixed
        },
    ))
}

// Docker stats without names subscribes before listing members.
// Report observed transitions only, with no historical or durable cursor.
fn changes(old: &Snapshot, new: &Snapshot) -> Vec<String> {
    let mut lines = vec![];
    let mut emit = |action: &str, r: &Entry| {
        let now = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap_or_default();
        let event = json!({"Type":"container","Action":action,"Actor":{"ID":r.id,
            "Attributes":{"name":name(&old.project,r)}},"time":now.as_secs(),"timeNano":now.as_nanos() as u64});
        lines.push(event.to_string() + "\n");
    };
    for r in &old.entries {
        let current = new.entries.iter().find(|n| n.id == r.id);
        if r.exit.is_none()
            && current.is_none_or(|n| n.exit.is_some() || n.details.instance != r.details.instance)
        {
            emit("die", r);
        }
        if current.is_none() {
            emit("destroy", r);
        }
    }
    for r in &new.entries {
        if r.exit.is_none()
            && !old.entries.iter().any(|n| {
                n.id == r.id && n.exit.is_none() && n.details.instance == r.details.instance
            })
        {
            emit("start", r);
        }
    }
    lines
}

pub(super) fn run(mut s: UnixStream, mut mode: Mode) -> Result<()> {
    if matches!(mode, Mode::Fixed | Mode::Logs) {
        return Ok(());
    }
    let until = Instant::now() + Duration::from_secs(60);
    let mut poll = libc::pollfd {
        fd: s.as_raw_fd(),
        events: libc::POLLRDHUP,
        revents: 0,
    };
    while Instant::now() < until && unsafe { libc::poll(&mut poll, 1, 500) } == 0 {
        match &mut mode {
            Mode::Stats(last) => {
                let (now, line) = next(last)?;
                s.write_all(line.as_bytes())?;
                **last = now;
            }
            Mode::Events(last) => {
                let view = snapshot()?;
                for line in changes(last, &view) {
                    s.write_all(line.as_bytes())?;
                }
                *last = view;
            }
            _ => break,
        }
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn stdout_framing_and_tail() -> Result<()> {
        let lines = ["one".into(), "two".into()];
        assert_eq!(frame(&lines, 1)?.as_bytes(), b"\x01\0\0\0\0\0\0\x04two\n");
        assert!(frame(&lines, 0)?.is_empty());
        assert!(frame(&["a".repeat(127)], 1).is_err());
        assert!(frame(&["\x1b".into()], 1).is_err());
        Ok(())
    }

    #[test]
    fn reject_stale_or_regressing_samples() {
        let entry = |instance: &str, n: u64| Entry {
            id: "aa".into(),
            image: "repo".into(),
            service: "web".into(),
            created: 10,
            health: "healthy".into(),
            exit: None,
            executable: "/server".into(),
            details: api::inventory::Details {
                instance: instance.into(),
                sample: Some(Sample {
                    timestamp: n,
                    cpu_ns: n,
                    system_ns: n * 5,
                    cpus: 1,
                    memory: 4,
                    inactive_file: 0,
                    tasks: 1,
                    rx: 1,
                    tx: 2,
                    block_bytes: None,
                }),
                ..Default::default()
            },
        };
        let first = entry("a", 2);
        assert!(pair("demo", &first, &entry("b", 3)).is_err());
        assert!(pair("demo", &first, &entry("a", 1)).is_err());
        let data = pair("demo", &first, &entry("a", 3)).unwrap();
        assert_eq!(data["precpu_stats"]["cpu_usage"]["total_usage"], 2);
        assert!(data.get("blkio_stats").is_none());
    }
}
