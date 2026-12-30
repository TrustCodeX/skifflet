use anyhow::{bail, ensure, Context, Result};
use serde_json::{json, Value};
use skifflet_client::inventory::Snapshot;
use std::collections::BTreeMap;

fn decode(s: &str) -> Result<String> {
    let mut out = vec![];
    let mut bytes = s.bytes();
    while let Some(b) = bytes.next() {
        out.push(match b {
            b'+' => b' ',
            b'%' => {
                let mut digit = || {
                    bytes
                        .next()
                        .and_then(|v| (v as char).to_digit(16))
                        .context("bad escape")
                };
                (digit()? * 16 + digit()?) as u8
            }
            _ => b,
        });
    }
    Ok(String::from_utf8(out)?)
}

// serde_json::Value would silently overwrite duplicate filters. Reject
// ambiguous input both at the selector level and in Docker's value sets.
struct Unique<T>(BTreeMap<String, T>);

impl<'de, T: serde::Deserialize<'de>> serde::Deserialize<'de> for Unique<T> {
    fn deserialize<D: serde::Deserializer<'de>>(d: D) -> std::result::Result<Self, D::Error> {
        struct Object<T>(std::marker::PhantomData<T>);
        impl<'de, T: serde::Deserialize<'de>> serde::de::Visitor<'de> for Object<T> {
            type Value = Unique<T>;
            fn expecting(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
                f.write_str("a filter object with unique keys")
            }
            fn visit_map<M: serde::de::MapAccess<'de>>(
                self,
                mut map: M,
            ) -> std::result::Result<Self::Value, M::Error> {
                let mut entries = BTreeMap::new();
                while let Some((k, v)) = map.next_entry()? {
                    if entries.insert(k, v).is_some() {
                        return Err(serde::de::Error::custom("duplicate filter"));
                    }
                }
                Ok(Unique(entries))
            }
        }
        d.deserialize_map(Object(std::marker::PhantomData))
    }
}

#[derive(serde::Deserialize)]
#[serde(untagged)]
enum Values {
    Array(Vec<String>),
    Set(Unique<bool>),
}

#[derive(Default)]
pub struct Options {
    all: bool,
    filters: BTreeMap<String, Vec<String>>,
}

impl Options {
    pub fn parse(query: &str) -> Result<Self> {
        let args = query_args(query)?;
        let flag = |k: &str| -> Result<bool> {
            match args.get(k).map(String::as_str) {
                None | Some("0" | "false") => Ok(false),
                Some("1" | "true") => Ok(true),
                _ => bail!("invalid boolean"),
            }
        };
        let mut all = flag("all")?;
        ensure!(
            !flag("size")?
                && args
                    .keys()
                    .all(|k| matches!(k.as_str(), "all" | "size" | "filters"))
        );
        let mut filters = BTreeMap::new();
        if let Some(raw) = args.get("filters") {
            for (key, v) in serde_json::from_str::<Unique<Values>>(raw)?.0 {
                let values = match v {
                    Values::Array(a) => a,
                    Values::Set(set) => {
                        ensure!(set.0.values().all(|v| *v));
                        set.0.into_keys().collect()
                    }
                };
                ensure!(!values.is_empty());
                for val in &values {
                    ensure!(!val.is_empty() && val.len() <= 128);
                    match key.as_str() {
                        "status" => {
                            ensure!(matches!(val.as_str(), "running" | "exited"));
                            all = true;
                        }
                        "id" => {
                            ensure!(val.len() <= 64 && val.bytes().all(|b| b.is_ascii_hexdigit()))
                        }
                        "name" => ensure!(val
                            .bytes()
                            .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'_' | b'-' | b'/'))),
                        "label" => {
                            ensure!(val.bytes().all(|b| b.is_ascii_alphanumeric()
                                || matches!(b, b'_' | b'-' | b'.' | b'=')))
                        }
                        _ => bail!("unsupported filter"),
                    }
                }
                filters.insert(key, values);
            }
        }
        Ok(Self { all, filters })
    }

    pub fn render(&self, mut snapshot: Snapshot) -> Value {
        let mut result = Vec::new();
        snapshot
            .entries
            .sort_by(|a, b| b.created.cmp(&a.created).then(a.id.cmp(&b.id)));
        for r in snapshot.entries {
            if !self.all && r.exit.is_some() {
                continue;
            }
            let name = format!("/{}-{}-1", snapshot.project, r.service);
            let (state, status) = match r.exit {
                Some(n) => ("exited", format!("Exited ({n})")),
                None => (
                    "running",
                    match r.health.as_str() {
                        "healthy" | "unhealthy" => format!("Up ({})", r.health),
                        _ => "Up".to_owned(),
                    },
                ),
            };
            let labels = json!({"com.docker.compose.project":snapshot.project,"com.docker.compose.service":r.service});
            if !self.filters.iter().all(|(key, values)| match key.as_str() {
                "label" => values.iter().all(|v| match v.split_once('=') {
                    Some((k, want)) => labels.get(k).and_then(Value::as_str) == Some(want),
                    None => labels.get(v).is_some(),
                }),
                "name" => values.iter().any(|v| name.contains(v)),
                "status" => values.iter().any(|v| v == state),
                "id" => values.iter().any(|v| r.id.starts_with(v)),
                _ => false,
            }) {
                continue;
            }
            result.push(
                json!({"Id":r.id,"Names":[name],"Image":r.image,"Command":r.executable,"ImageID":r.details.config,
                "NetworkSettings":super::resources::settings(&r),"Mounts":super::resources::mounts(&r),
                "Created":r.created,"State":state,"Status":status,"Labels":labels,"Ports":[]}),
            );
        }
        Value::Array(result)
    }
}

pub(super) fn query_args(query: &str) -> Result<BTreeMap<String, String>> {
    let mut args = BTreeMap::new();
    if !query.is_empty() {
        for part in query.split('&') {
            let (key, val) = part.split_once('=').context("key=value required")?;
            ensure!(args.insert(decode(key)?, decode(val)?).is_none());
        }
    }
    Ok(args)
}

#[cfg(test)]
mod tests {
    use super::*;
    use skifflet_client::inventory::Entry;
    fn sample(query: &str) -> Value {
        Options::parse(query).unwrap().render(Snapshot {
            project: "inventory".into(),
            volumes: vec![],
            entries: ["cache", "queue"]
                .iter()
                .enumerate()
                .map(|(i, s)| Entry {
                    id: if i == 0 { "a" } else { "b" }.repeat(64),
                    service: s.to_string(),
                    details: Default::default(),
                    image: "image".into(),
                    executable: "/server".into(),
                    created: 10,
                    health: "healthy".into(),
                    exit: (i == 1).then_some(0),
                })
                .collect(),
        })
    }
    #[test]
    fn hide_stopped_unless_selected() {
        assert_eq!(sample("").as_array().unwrap().len(), 1);
        assert_eq!(sample("all=1")[1]["State"], "exited");
        assert_eq!(
            sample("filters=%7B%22status%22%3A%5B%22exited%22%5D%7D")[0]["Status"],
            "Exited (0)"
        );
    }
    #[test]
    fn combine_filters() {
        let rows = sample(
            r#"all=true&filters={"name":{"queue":true},"label":["com.docker.compose.project=inventory","com.docker.compose.service=queue"],"id":["bb"]}"#,
        );
        assert_eq!(rows[0]["Names"][0], "/inventory-queue-1");
        assert_eq!(
            sample(r#"filters={"id":["a"],"name":["queue"]}"#),
            json!([])
        );
    }
    #[test]
    fn decline_unknown_options() {
        for s in [
            "all=1&all=0",
            r#"filters={"name":["a"],"name":["b"]}"#,
            r#"filters={"id":{"abc":false,"abc":true}}"#,
            "size=1",
            "all=yes",
            "bad=%",
            "filters=%gg",
            r#"filters={"volume":["net"]}"#,
            r#"filters={"name":[".*"]}"#,
            r#"filters={"status":["dead"]}"#,
        ] {
            assert!(Options::parse(s).is_err());
        }
    }
}
