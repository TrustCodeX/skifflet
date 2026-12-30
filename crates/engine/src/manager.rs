//! Read a fresh service snapshot on the system manager's private D-Bus peer.
//! Only the connection is reused. No signal or cached value proves ownership.
use crate::host::Fields;
use anyhow::{ensure, Context, Result};
use dbus::{arg::ArgType, channel::Channel, Message};
use std::{cell::RefCell, time::Duration};

thread_local! {
    static PEER: RefCell<Option<Channel>> = const { RefCell::new(None) };
}

fn path(unit: &str) -> Result<String> {
    let id = unit
        .strip_prefix("skifflet-")
        .and_then(|s| s.strip_suffix(".service"))
        .context("unit")?;
    ensure!(id.len() == 32 && id.bytes().all(|b| b.is_ascii_hexdigit()));
    Ok(format!(
        "/org/freedesktop/systemd1/unit/skifflet_2d{id}_2eservice"
    ))
}

pub fn snapshot(unit: &str) -> Result<Fields> {
    let request = Message::new_method_call(
        "org.freedesktop.systemd1",
        path(unit)?,
        "org.freedesktop.DBus.Properties",
        "GetAll",
    )
    .map_err(anyhow::Error::msg)?
    .append1("");
    PEER.with(|slot| {
        let peer = match slot.take() {
            Some(peer) => peer,
            None => Channel::open_private("unix:path=/run/systemd/private")?,
        };
        let reply = peer.send_with_reply_and_block(request, Duration::from_millis(500))?;
        let fields = decode(&reply)?;
        slot.replace(Some(peer));
        Ok(fields)
    })
}

fn decode(reply: &Message) -> Result<Fields> {
    let mut props = reply
        .iter_init()
        .recurse(ArgType::Array)
        .context("properties")?;
    let mut fields = Fields::new();
    while props.arg_type() != ArgType::Invalid {
        let mut entry = props.recurse(ArgType::DictEntry).context("entry")?;
        let key = entry.read::<&str>()?;
        let mut value = entry.recurse(ArgType::Variant).context("variant")?;
        let text = match key {
            "ControlGroup" | "LoadState" | "ActiveState" | "NotifyAccess" | "Restart" => {
                Some(value.read::<String>()?)
            }
            "MainPID" => Some(value.read::<u32>()?.to_string()),
            "RuntimeMaxUSec" => Some(match value.read::<u64>()? {
                u64::MAX => "infinity".into(),
                12_000_000 => "12s".into(),
                60_000_000 => "1min".into(),
                600_000_000 => "10min".into(),
                other => format!("{other}us"),
            }),
            "InvocationID" => {
                let bytes = value.read::<&[u8]>()?;
                Some(format!("{:032x}", u128::from_be_bytes(bytes.try_into()?)))
            }
            _ => None,
        };
        if let Some(text) = text {
            ensure!(fields.insert(key.into(), text).is_none());
        }
        props.next();
    }
    ensure!(fields.len() == 8, "incomplete service snapshot");
    Ok(fields)
}

#[cfg(test)]
mod tests {
    use super::*;
    use dbus::arg::{PropMap, Variant};
    fn response(runtime: u64, id: Vec<u8>) -> Message {
        let mut map = PropMap::new();
        for (key, s) in [
            ("ControlGroup", "/test"),
            ("LoadState", "loaded"),
            ("ActiveState", "active"),
            ("NotifyAccess", "none"),
            ("Restart", "no"),
        ] {
            map.insert(key.into(), Variant(Box::new(s.to_owned())));
        }
        map.insert("InvocationID".into(), Variant(Box::new(id)));
        map.insert("MainPID".into(), Variant(Box::new(123u32)));
        map.insert("RuntimeMaxUSec".into(), Variant(Box::new(runtime)));
        Message::new_signal("/test", "org.example.Test", "Snapshot")
            .unwrap()
            .append1(map)
    }
    #[test]
    fn preserves_manager_evidence() -> Result<()> {
        for (limit, expected) in [
            (u64::MAX, "infinity"),
            (12_000_000, "12s"),
            (60_000_000, "1min"),
            (600_000_000, "10min"),
            (12_000_001, "12000001us"),
        ] {
            let f = decode(&response(limit, (0..16).collect()))?;
            assert_eq!(f["InvocationID"], "000102030405060708090a0b0c0d0e0f");
            assert_eq!(f["MainPID"], "123");
            assert_eq!(f["RuntimeMaxUSec"], expected);
        }
        Ok(())
    }
    #[test]
    fn rejects_missing_or_malformed_evidence() {
        assert!(decode(&response(1, vec![0; 15])).is_err());
        assert!(decode(
            &Message::new_signal("/test", "org.example.Test", "Snapshot")
                .unwrap()
                .append1(PropMap::new())
        )
        .is_err());
        assert!(path("other.service").is_err());
    }
}
