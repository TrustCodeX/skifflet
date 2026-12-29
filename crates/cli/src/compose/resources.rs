//! Parse declarations only. No mounts, sockets, health processes or host path access.
use super::*;
use serde_json::json;
use std::net::Ipv4Addr;

fn number(s: &str) -> Result<u16> {
    let n = s.parse::<u16>().context("expected a single port")?;
    ensure!(n > 0 && n.to_string() == s, "invalid port number");
    Ok(n)
}

fn port(v: &Value) -> Result<Value> {
    let (ip, published, target, protocol) = if let Some(map) = v.as_object() {
        fields(
            v,
            &["host_ip", "published", "target", "protocol", "mode"],
            "port",
        )?;
        ensure!(
            !map.contains_key("mode") || v["mode"] == "ingress",
            "unsupported port mode"
        );
        let string = |k: &str| {
            map.get(k)
                .map(|p| p.as_str().context("expected a string"))
                .transpose()
        };
        (
            string("host_ip")?,
            string("published")?,
            number(&v["target"].to_string())?,
            string("protocol")?.unwrap_or("tcp"),
        )
    } else if v.is_u64() {
        (None, None, number(&v.to_string())?, "tcp")
    } else {
        let spec = v.as_str().context("expected a port declaration")?;
        let (addr, proto) = spec.split_once('/').unwrap_or((spec, "tcp"));
        let parts = addr.split(':').collect::<Vec<_>>();
        match parts.as_slice() {
            [target] => (None, None, number(target)?, proto),
            [published, target] => (None, Some(*published), number(target)?, proto),
            [ip, published, target] => (Some(*ip), Some(*published), number(target)?, proto),
            _ => bail!("unsupported port declaration"),
        }
    };
    ensure!(
        matches!(protocol, "tcp" | "udp"),
        "unsupported port protocol"
    );
    let mut out = json!({"mode":"ingress","protocol":protocol,"target":target});
    if let Some(host) = ip {
        host.parse::<Ipv4Addr>().context("expected IPv4 address")?;
        out["host_ip"] = json!(host);
    }
    if let Some(n) = published {
        number(n)?;
        out["published"] = json!(n);
    }
    Ok(out)
}

fn mount(v: &Value) -> Result<Value> {
    let (src, dest, ro, short) = if let Some(s) = v.as_str() {
        let parts = s.split(':').collect::<Vec<_>>();
        match parts.as_slice() {
            [a, b] | [a, b, "rw"] => (*a, *b, false, true),
            [a, b, "ro"] => (*a, *b, true, true),
            _ => bail!("expected a named volume"),
        }
    } else {
        let map = fields(v, &["type", "source", "target", "read_only"], "mount")?;
        ensure!(v["type"] == "volume", "only named volumes are supported");
        (
            v["source"].as_str().context("missing volume name")?,
            v["target"].as_str().context("missing volume target")?,
            map.get("read_only")
                .map(|v| v.as_bool().context("invalid read_only"))
                .transpose()?
                .unwrap_or(false),
            false,
        )
    };
    ensure!(
        name_ok(src)
            && dest.starts_with('/')
            && dest[1..].split('/').all(|s| !matches!(s, "" | "." | "..")
                && s.bytes()
                    .all(|b| b.is_ascii_alphanumeric() || b"._-".contains(&b))),
        "invalid volume name or target"
    );
    let mut out = json!({"type":"volume","source":src,"target":dest});
    if short {
        out["volume"] = json!({});
    }
    if ro {
        out["read_only"] = json!(true);
    }
    Ok(out)
}

pub(super) fn service_fields(v: &Value) -> Result<Map<String, Value>> {
    let mut out = Map::new();
    if let Some(mode) = v.get("network_mode") {
        ensure!(
            mode == "none",
            "only network_mode none or the default network is supported"
        );
        out.insert("network_mode".into(), mode.clone());
    } else {
        out.insert("networks".into(), json!({"default":null}));
    }
    if let Some(policy) = v.get("pull_policy") {
        ensure!(
            policy == "never",
            "only explicit pull_policy never is supported"
        );
        out.insert("pull_policy".into(), policy.clone());
    }
    if let Some(readonly) = v.get("read_only") {
        if readonly.as_bool().context("read_only requires a boolean")? {
            out.insert("read_only".into(), json!(true));
        }
    }
    for key in ["ports", "volumes"] {
        if let Some(specs) = v.get(key) {
            let list = specs.as_array().context("expected a resource list")?;
            ensure!((1..=32).contains(&list.len()), "expected 1 to 32 entries");
            let mut entries = vec![];
            let mut targets = BTreeSet::new();
            for spec in list {
                let value = if key == "ports" {
                    ensure!(v.get("network_mode").is_none(), "ports require a network");
                    port(spec)?
                } else {
                    let item = mount(spec)?;
                    ensure!(
                        targets.insert(item["target"].clone().to_string()),
                        "duplicate volume target"
                    );
                    item
                };
                ensure!(!entries.contains(&value), "duplicate declaration");
                entries.push(value);
            }
            out.insert(key.into(), Value::Array(entries));
        }
    }
    if let Some(health) = v.get("healthcheck") {
        fields(health, &["test"], "healthcheck")?;
        let test = health["test"]
            .as_array()
            .context("expected healthcheck.test array")?;
        ensure!(
            (2..=32).contains(&test.len())
                && test[0] == "CMD"
                && test.iter().all(|x| x.as_str().is_some_and(|s| !s.is_empty()
                    && s.len() <= 256
                    && !s.contains('$')
                    && !s.chars().any(char::is_control))),
            "only literal CMD healthchecks are supported"
        );
        out.insert("healthcheck".into(), health.clone());
    }
    Ok(out)
}

pub(super) fn project_fields(
    name: &str,
    services: &BTreeMap<String, Service>,
    doc: &Value,
) -> Result<Map<String, Value>> {
    let mut out = Map::new();
    if services
        .values()
        .any(|s| s.resources.contains_key("networks"))
    {
        out.insert(
            "networks".into(),
            json!({"default":{"name":format!("{name}_default"),"ipam":{}}}),
        );
    }
    let mut declared = BTreeSet::new();
    if let Some(volumes) = doc.get("volumes") {
        for (key, opts) in volumes.as_object().context("volumes must be a map")? {
            ensure!(
                name_ok(key) && (opts.is_null() || opts == &json!({})),
                "only local named volumes with default options are supported"
            );
            declared.insert(key.as_str());
        }
    }
    let mut used = Map::new();
    for (service, s) in services {
        if let Some(Value::Array(mounts)) = s.resources.get("volumes") {
            for m in mounts {
                let key = m["source"].as_str().context("missing volume name")?;
                ensure!(
                    declared.contains(key),
                    "services.{service}.volumes references undefined volume {key}"
                );
                used.insert(key.to_string(), json!({"name":format!("{name}_{key}")}));
            }
        }
    }
    if !used.is_empty() {
        out.insert("volumes".into(), Value::Object(used));
    }
    Ok(out)
}
