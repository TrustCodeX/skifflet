//! Sample only the current, verified workload. The caller checks identity on both sides.
use super::*;
use api::inventory::Sample;
use std::time::{SystemTime, UNIX_EPOCH};

fn field(s: &str, key: &str) -> Result<u64> {
    for row in s.lines() {
        let mut c = row.split_whitespace();
        if c.next() == Some(key) {
            return Ok(c.next().context("counter")?.parse()?);
        }
    }
    anyhow::bail!("missing counter")
}

pub(super) fn read(i: &Intent, pid: u32) -> Result<Sample> {
    let dir = Path::new("/sys/fs/cgroup/skifflet.slice")
        .join(i.unit())
        .join("workload");
    let file = |key: &str| fs::read_to_string(dir.join(key));
    let number = |key: &str| -> Result<u64> { Ok(file(key)?.trim().parse()?) };
    ensure!(file("cgroup.procs")?.lines().any(|p| p == pid.to_string()));
    let cpu_ns = field(&file("cpu.stat")?, "usage_usec")?
        .checked_mul(1000)
        .context("usage")?;
    let cpu = fs::read_to_string("/proc/stat")?;
    let cpus = cpu
        .lines()
        .filter(|line| {
            line.strip_prefix("cpu")
                .is_some_and(|v| v.starts_with(|c: char| c.is_ascii_digit()))
        })
        .count() as u64;
    let ticks = cpu
        .lines()
        .next()
        .context("cpu total")?
        .split_whitespace()
        .skip(1)
        .take(8)
        .map(str::parse::<u64>)
        .collect::<Result<Vec<_>, _>>()?;
    let hz = unsafe { libc::sysconf(libc::_SC_CLK_TCK) };
    ensure!(hz > 0 && cpus > 0 && ticks.len() == 8);
    let system_ns = (ticks.into_iter().map(u128::from).sum::<u128>() * 1_000_000_000 / hz as u128)
        .try_into()?;
    let mut read = 0;
    let mut write = 0;
    let block = match file("io.stat") {
        Ok(s) => Some(s),
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => None,
        Err(e) => return Err(e.into()),
    };
    for v in block.as_deref().unwrap_or_default().split_whitespace() {
        if let Some(n) = v.strip_prefix("rbytes=") {
            read += n.parse::<u64>()?;
        }
        if let Some(n) = v.strip_prefix("wbytes=") {
            write += n.parse::<u64>()?;
        }
    }
    let mut rx = 0;
    let mut tx = 0;
    for line in fs::read_to_string(format!("/proc/{pid}/net/dev"))?
        .lines()
        .skip(2)
    {
        let (name, data) = line.split_once(':').context("interface")?;
        if name.trim() == "lo" {
            continue;
        }
        let fields: Vec<_> = data.split_whitespace().collect();
        ensure!(fields.len() == 16);
        rx += fields[0].parse::<u64>()?;
        tx += fields[8].parse::<u64>()?;
    }
    Ok(Sample {
        cpu_ns,
        system_ns,
        cpus,
        memory: number("memory.current")?,
        inactive_file: field(&file("memory.stat")?, "inactive_file")?,
        tasks: number("pids.current")?,
        block_bytes: block.map(|_| [read, write]),
        rx,
        tx,
        timestamp: SystemTime::now()
            .duration_since(UNIX_EPOCH)?
            .as_nanos()
            .try_into()?,
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn require_exact_counters() {
        assert_eq!(
            field("usage_usec 321\nuser_usec 99", "usage_usec").unwrap(),
            321
        );
        assert!(field("anon 27", "inactive_file").is_err());
        assert!(field("usage_usec -1", "usage_usec").is_err());
    }
}
