//! Operator authorization is deployment data. A request never supplies a path.
use super::*;
use serde::{Deserialize, Serialize};
use std::{collections::BTreeMap, sync::OnceLock};

const POLICY: &str = "/opt/skifflet-v070/oci.json";
type Admissions = BTreeMap<String, Admission>;
static IMAGES: OnceLock<Admissions> = OnceLock::new();

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Admission {
    pub manifest: String,
    pub size: u64,
    pub tree: String,
    commands: Vec<Vec<String>>,
}

fn hex(s: &str) -> bool {
    s.len() == 64
        && s.bytes()
            .all(|c| c.is_ascii_hexdigit() && !c.is_ascii_uppercase())
}
fn literal(s: &str) -> bool {
    s.len() <= 256 && !s.chars().any(char::is_control)
}
fn policy(bytes: &[u8]) -> Result<Admissions> {
    let items: Admissions = serde_json::from_slice(bytes)?;
    ensure!(items.len() <= 8, "image limit");
    for (name, a) in &items {
        ensure!(hex(&a.manifest) && hex(&a.tree) && name == &format!("oci@sha256:{}", a.manifest));
        ensure!((1..=65536).contains(&a.size) && (1..=16).contains(&a.commands.len()));
        for cmd in &a.commands {
            ensure!(
                cmd.len() <= 32
                    && cmd.iter().all(|arg| literal(arg))
                    && cmd
                        .first()
                        .is_none_or(|x| !x.is_empty() && !x.starts_with("--"))
                    && serde_json::to_vec(cmd)?.len() <= 1024
            );
        }
    }
    Ok(items)
}

pub fn load() -> Result<()> {
    let path = Path::new(POLICY);
    let dir = path.parent().unwrap().symlink_metadata()?;
    ensure!(dir.is_dir() && dir.uid() == 0 && dir.mode() & 0o022 == 0);
    let entries = match path.symlink_metadata() {
        Ok(m) => {
            ensure!(
                m.is_file()
                    && m.uid() == 0
                    && m.gid() == 0
                    && m.nlink() == 1
                    && m.mode() & 0o7777 == 0o444
                    && m.len() <= 65536,
                "invalid admission file"
            );
            policy(&fs::read(path)?)?
        }
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => Admissions::new(),
        Err(e) => return Err(e.into()),
    };
    ensure!(IMAGES.set(entries).is_ok());
    Ok(())
}
pub fn identity() -> Result<String> {
    Ok(digest(serde_json::to_vec(&IMAGES.get())?))
}
pub fn names() -> impl Iterator<Item = &'static str> {
    IMAGES
        .get()
        .into_iter()
        .flat_map(|p| p.keys().map(String::as_str))
}
pub fn find(name: &str) -> Option<&'static Admission> {
    IMAGES.get()?.get(name)
}
pub fn reference(value: &str) -> Option<&'static str> {
    IMAGES
        .get()?
        .get_key_value(value)
        .map(|(key, _)| key.as_str())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn admission_is_data_only() {
        let key = format!("oci@sha256:{}", "a".repeat(64));
        let mut p = json!({(key.clone()):{"manifest":"a".repeat(64),"size":600,"tree":"b".repeat(64),"commands":[[],["id","-u"]]}});
        assert!(policy(&serde_json::to_vec(&p).unwrap()).is_ok());
        for (field, value) in [
            ("size", json!(0)),
            ("manifest", json!("c".repeat(64))),
            ("tree", json!("../outside")),
            ("commands", json!([["--volume"]])),
            ("path", json!("/tmp")),
        ] {
            let old = p.clone();
            p[&key][field] = value;
            assert!(policy(&serde_json::to_vec(&p).unwrap()).is_err());
            p = old;
        }
    }
}
