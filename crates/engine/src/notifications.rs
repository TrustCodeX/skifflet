//! A dedicated system bus connection keeps signals out of synchronous property replies.
//! Signals are wake hints. Only reconciliation may act on manager evidence.
use anyhow::{ensure, Context, Result};
use dbus::{channel::Channel, Message, MessageType};
use std::time::{Duration, Instant};

const MANAGER: &str = "org.freedesktop.systemd1.Manager";
const PROPERTIES: &str = "org.freedesktop.DBus.Properties";
const RETRY: Duration = Duration::from_secs(5);

#[derive(Default)]
pub struct Subscription {
    peer: Option<Channel>,
    retry: Option<Instant>,
}

fn relevant(msg: &Message) -> bool {
    if msg.msg_type() != MessageType::Signal {
        return false;
    }
    match (msg.interface().as_deref(), msg.member().as_deref()) {
        (Some(PROPERTIES), Some("PropertiesChanged")) => msg
            .path()
            .is_some_and(|p| p.starts_with("/org/freedesktop/systemd1/unit/skifflet_2d")),
        (Some(MANAGER), Some("UnitNew" | "UnitRemoved")) => msg
            .get1::<&str>()
            .is_some_and(|u| u.starts_with("skifflet-")),

        _ => false,
    }
}

fn subscribe() -> Result<Channel> {
    // Use the broker for subscriptions. Only property reads use the manager's
    // private socket. Bound Hello as well as AddMatch and Subscribe.
    let mut peer = Channel::open_private("unix:path=/run/dbus/system_bus_socket")?;
    let broker = |method: &'static str| {
        Message::new_method_call(
            "org.freedesktop.DBus",
            "/org/freedesktop/DBus",
            "org.freedesktop.DBus",
            method,
        )
        .map_err(anyhow::Error::msg)
    };
    let deadline = Instant::now() + Duration::from_millis(500);
    let call = |request: Message| -> Result<()> {
        let remaining = deadline
            .checked_duration_since(Instant::now())
            .context("subscription deadline")?;
        peer.send_with_reply_and_block(request, remaining)?;
        Ok(())
    };
    call(broker("Hello")?)?;
    for rule in [
        "type='signal',sender='org.freedesktop.systemd1',interface='org.freedesktop.DBus.Properties',member='PropertiesChanged',path_namespace='/org/freedesktop/systemd1/unit'",
        "type='signal',sender='org.freedesktop.systemd1',interface='org.freedesktop.systemd1.Manager'",
        "type='signal',sender='org.freedesktop.DBus',interface='org.freedesktop.DBus',member='NameOwnerChanged',arg0='org.freedesktop.systemd1'",
    ] {
        call(broker("AddMatch")?.append1(rule))?;
    }
    let request = Message::new_method_call(
        "org.freedesktop.systemd1",
        "/org/freedesktop/systemd1",
        MANAGER,
        "Subscribe",
    )
    .map_err(anyhow::Error::msg)?;
    call(request)?;
    peer.set_watch_enabled(true);
    ensure!(peer.watch().read);
    Ok(peer)
}

impl Subscription {
    // The first tick after connecting closes the gap before Subscribe.
    pub fn channel(&mut self) -> Result<Option<(&Channel, bool)>> {
        if self.retry.is_some_and(|when| Instant::now() < when) {
            return Ok(None);
        }
        let fresh = self.peer.is_none();
        if fresh {
            self.peer = Some(subscribe()?);
            self.retry = None;
        }
        Ok(self.peer.as_ref().map(|peer| (peer, fresh)))
    }

    pub fn failed(&mut self) {
        self.peer = None;
        self.retry = Some(Instant::now() + RETRY);
    }
}

pub fn changed(peer: &Channel) -> Result<bool> {
    ensure!(peer.read_write(Some(Duration::ZERO)).is_ok() && peer.is_connected());
    let mut dirty = false;
    // Bound work under a signal storm even if no queued message is relevant.
    for _ in 0..128 {
        let Some(msg) = peer.pop_message() else {
            return Ok(dirty);
        };
        if msg.msg_type() == MessageType::Signal {
            ensure!(
                !matches!(
                    (msg.interface().as_deref(), msg.member().as_deref()),
                    (Some(MANAGER), Some("Reloading"))
                        | (Some("org.freedesktop.DBus"), Some("NameOwnerChanged"))
                ),
                "manager changed, renewing subscription"
            );
        }
        dirty |= relevant(&msg);
    }
    Ok(true)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn filters_unrelated_units() {
        let property = |u: &str| {
            Message::new_signal(
                format!("/org/freedesktop/systemd1/unit/{u}"),
                PROPERTIES,
                "PropertiesChanged",
            )
            .unwrap()
        };
        assert!(relevant(&property("skifflet_2d123_2eservice")));
        assert!(!relevant(&property("unrelated_2eservice")));
        let removed = |u: &str| {
            Message::new_signal("/org/freedesktop/systemd1", MANAGER, "UnitRemoved")
                .unwrap()
                .append1(u)
        };
        assert!(relevant(&removed("skifflet-123.service")));
        assert!(!relevant(&removed("unrelated.service")));
    }

    #[test]
    fn disconnect_uses_short_audits_before_retry() {
        let mut sub = Subscription::default();
        sub.failed();
        assert!(sub.channel().unwrap().is_none());
    }
}
