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
    if *v == skifflet_client::output_bind() || *v == skifflet_client::scratch_mount() {
        return Ok(v.clone());
    }
    if v.get("type").cloned().unwrap_or_default() == "bind" {
        ensure!(
            *v == skifflet_client::compose_bind(),
            "expected operator input bind with create_host_path disabled"
        );
        return Ok(v.clone());
    }
    let (src, dest, ro, options) = if let Some(s) = v.as_str() {
        let mut parts = s.split(':');
        let src = parts.next().context("missing volume name")?;
        let dest = parts.next().context("expected a named volume")?;
        let mut readonly = None;
        let mut nocopy = false;
        if let Some(modes) = parts.next() {
            for mode in modes.split(',') {
                match mode {
                    "ro" | "rw" if readonly.is_none() => readonly = Some(mode == "ro"),
                    "nocopy" if !nocopy => nocopy = true,
                    _ => bail!("unsupported or conflicting volume options"),
                }
            }
        }
        ensure!(parts.next().is_none(), "unsupported mount syntax");
        (src, dest, readonly.unwrap_or(false), Some(nocopy))
    } else {
        let map = fields(
            v,
            &["type", "source", "target", "read_only", "volume"],
            "mount",
        )?;
        ensure!(v["type"] == "volume", "only named volumes are supported");
        let boolean = |x: &Value| x.as_bool().context("expected a boolean mount option");
        let opts = map
            .get("volume")
            .map(|opts| {
                let opts = fields(opts, &["nocopy"], "mount.volume")?;
                Ok::<_, anyhow::Error>(
                    opts.get("nocopy")
                        .map(boolean)
                        .transpose()?
                        .unwrap_or(false),
                )
            })
            .transpose()?;
        (
            v["source"].as_str().context("missing volume name")?,
            v["target"].as_str().context("missing volume target")?,
            map.get("read_only")
                .map(boolean)
                .transpose()?
                .unwrap_or(false),
            opts,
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
    if let Some(nocopy) = options {
        out["volume"] = if nocopy {
            json!({"nocopy":true})
        } else {
            json!({})
        };
    }
    if ro {
        out["read_only"] = json!(true);
    }
    Ok(out)
}

pub(super) fn service_fields(v: &Value) -> Result<Map<String, Value>> {
    let mut out = Map::new();
    for k in ["mem_limit", "cpus", "pids_limit"] {
        if let Some(val) = v.get(k) {
            match k {
                "pids_limit" => ensure!(
                    val.as_u64().is_some_and(|n| (4..=64).contains(&n)),
                    "invalid pids_limit"
                ),
                "cpus" => ensure!(
                    (10..=1000).contains(&skifflet_client::cpu(
                        val.as_str().context("quote the CPU decimal")?
                    )?),
                    "invalid cpus"
                ),
                _ => ensure!(
                    val.as_str()
                        .and_then(|s| s.strip_suffix(['m', 'M']))
                        .and_then(|s| s.parse::<u16>().ok())
                        .is_some_and(|n| (16..=256).contains(&n)),
                    "invalid mem_limit"
                ),
            }
            out.insert(k.into(), val.clone());
        }
    }
    if let Some(networks) = v.get("networks") {
        ensure!(
            v.get("network_mode").is_none(),
            "network_mode conflicts with networks"
        );
        let mut attached = Map::new();
        match networks {
            Value::Array(names) => {
                for key in names {
                    let key = key.as_str().context("network name")?;
                    ensure!(
                        name_ok(key) && attached.insert(key.into(), Value::Null).is_none(),
                        "invalid or repeated network"
                    );
                }
            }
            Value::Object(map) => {
                for (key, settings) in map {
                    ensure!(name_ok(key), "invalid network");
                    let value = if settings.is_null() || *settings == json!({}) {
                        Value::Null
                    } else {
                        let aliases = settings["aliases"].as_array().context("expected aliases")?;
                        ensure!(
                            settings == &json!({"aliases":aliases})
                                && (1..=4).contains(&aliases.len())
                                && aliases.iter().all(|s| s.as_str().is_some_and(name_ok)),
                            "invalid aliases"
                        );
                        settings.clone()
                    };
                    attached.insert(key.clone(), value);
                }
            }
            _ => bail!("expected network list or map"),
        }
        ensure!(
            (1..=2).contains(&attached.len()),
            "expected one or two networks"
        );
        out.insert("networks".into(), Value::Object(attached));
    } else if let Some(mode) = v.get("network_mode") {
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
    if let Some(uid) = v.get("user") {
        ensure!(
            uid.as_str().is_some_and(skifflet_client::account),
            "unsupported service identity"
        );
        out.insert("user".into(), uid.clone());
    }
    if let Some(readonly) = v.get("read_only") {
        out.insert(
            "read_only".into(),
            json!(readonly.as_bool().context("read_only requires a boolean")?),
        );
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
    if let Some(secrets) = v.get("secrets") {
        ensure!(
            secrets
                .as_array()
                .is_some_and(|a| a.len() == 1 && a[0].as_str().is_some_and(name_ok)),
            "expected one external credential reference"
        );
        out.insert("secrets".into(), secrets.clone());
    }
    if let Some(env) = v.get("environment") {
        out.insert("environment".into(), env.clone());
    }
    if let Some(policy) = v.get("restart") {
        ensure!(
            matches!(
                policy.as_str(),
                Some("no" | "on-failure:1" | "on-failure:2")
            ),
            "unsupported restart policy"
        );
        out.insert("restart".into(), policy.clone());
    }
    if let Some(health) = v.get("healthcheck") {
        if health == &json!({"disable":true}) {
            out.insert("healthcheck".into(), health.clone());
            return Ok(out);
        }
        fields(
            health,
            &["test", "interval", "timeout", "retries", "start_period"],
            "healthcheck",
        )?;
        if v.get("pull_policy") == Some(&json!("never"))
            && v["image"].as_str().is_some_and(|s| s.contains("@sha256:"))
        {
            skifflet_client::Probe::parse(health)?;
        } else {
            ensure!(
                ["interval", "timeout"]
                    .iter()
                    .all(|k| health.get(*k).is_none_or(|v| v == "1s"))
                    && health.get("retries").is_none_or(|v| v == 2)
                    && health.get("start_period").is_none(),
                "unsupported check timing"
            );
        }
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
    let links = services
        .values()
        .filter_map(|s| s.resources.get("networks"))
        .collect::<Vec<_>>();
    if let Some(nets) = doc.get("networks") {
        let map = nets
            .as_object()
            .filter(|m| (1..=2).contains(&m.len()))
            .context("expected one or two networks")?;
        let mut normalized = Map::new();
        ensure!(
            links.iter().all(|link| link
                .as_object()
                .is_some_and(|m| m.keys().all(|n| map.contains_key(n)))),
            "undeclared network"
        );
        for (key, definition) in map {
            ensure!(
                name_ok(key)
                    && (*definition == json!({"internal":true})
                        || *definition == json!({"internal":true,"driver":"bridge"})),
                "expected an internal bridge"
            );
            ensure!(links.iter().any(|m| m.get(key).is_some()), "unused network");
            normalized.insert(
                key.clone(),
                json!({"name":format!("{name}_{key}"),"ipam":{},"driver":"bridge","internal":true}),
            );
        }
        out.insert("networks".into(), Value::Object(normalized));
    } else if !links.is_empty() {
        ensure!(
            links.iter().all(|m| **m == json!({"default":null})),
            "undeclared network"
        );
        out.insert(
            "networks".into(),
            json!({"default":{"name":format!("{name}_default"),"ipam":{}}}),
        );
    }
    let mut declared = BTreeMap::new();
    if let Some(secrets) = doc.get("secrets") {
        ensure!(
            secrets.as_object().is_some_and(|m| !m.is_empty()
                && m.iter().all(|(k, v)| name_ok(k)
                    && (v == &json!({"external":true}) || skifflet_client::file_secret(k, v)))),
            "expected external or operator-file credentials"
        );
        out.insert("secrets".into(), secrets.clone());
    }
    ensure!(
        services
            .values()
            .any(|s| s.resources.contains_key("secrets"))
            == doc.get("secrets").is_some(),
        "missing or unused secret declarations"
    );
    if let Some(volumes) = doc.get("volumes") {
        for (key, opts) in volumes.as_object().context("volumes must be a map")? {
            ensure!(name_ok(key), "invalid volume key");
            if !opts.is_null() {
                fields(
                    opts,
                    &["name", "driver", "external"],
                    &format!("volumes.{key}"),
                )?;
            }
            let external = opts
                .get("external")
                .map(|v| v.as_bool().context("external must be boolean"))
                .transpose()?
                .unwrap_or(false);
            let effective = match opts.get("name") {
                Some(n) => n
                    .as_str()
                    .filter(|n| name_ok(n))
                    .context("invalid explicit volume name")?
                    .to_owned(),
                None if external => key.clone(),
                None => format!("{name}_{key}"),
            };
            let mut normalized = json!({"name":effective});
            if external {
                normalized["external"] = json!(true);
            }
            if let Some(driver) = opts.get("driver") {
                ensure!(
                    !external && driver == "local",
                    "only local, non-external driver declarations are supported"
                );
                normalized["driver"] = driver.clone();
            }
            declared.insert(key.as_str(), normalized);
        }
    }
    let mut used = Map::new();
    for (service, s) in services {
        if let Some(Value::Array(mounts)) = s.resources.get("volumes") {
            for m in mounts {
                if m["type"] != "volume" {
                    continue;
                }
                let key = m["source"].as_str().context("missing volume name")?;
                let declaration = declared.get(key).with_context(|| {
                    format!("services.{service}.volumes references undefined volume {key}")
                })?;
                used.insert(key.to_string(), declaration.clone());
            }
        }
    }
    if !used.is_empty() {
        out.insert("volumes".into(), Value::Object(used));
    }
    Ok(out)
}
