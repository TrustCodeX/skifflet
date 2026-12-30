//! Keep journal subprocesses off the controller loop. At most one collection at once.
use super::*;
use std::sync::atomic::{AtomicBool, Ordering};

static BUSY: AtomicBool = AtomicBool::new(false);
struct Permit;
impl Drop for Permit {
    fn drop(&mut self) {
        BUSY.store(false, Ordering::Release);
    }
}

// Only constant messages from the synthetic fixture cross this boundary.
// Never relay the prefix, metadata, or arbitrary journal text.
fn reviewed(line: &str) -> Option<&'static str> {
    [
        "Server initialized",
        "Ready to accept connections tcp",
        "User requested shutdown...",
        "Redis is now ready to exit, bye bye...",
    ]
    .into_iter()
    .find(|msg| {
        line.strip_suffix(msg)
            .is_some_and(|p| p.ends_with(" * ") || p.ends_with(" # "))
    })
}

impl Engine {
    pub(crate) fn serve_logs(&self, listener: &UnixListener, project: &str) -> Result<()> {
        let mut stream = match listener.accept() {
            Ok((s, _)) => s,
            Err(e) if e.kind() == std::io::ErrorKind::WouldBlock => return Ok(()),
            Err(e) => return Err(e.into()),
        };
        if api::require_uid(&stream, UID).is_err() || BUSY.swap(true, Ordering::Acquire) {
            return Ok(());
        }
        let permit = Permit;
        let Some(g) = self
            .group(Some(project))?
            .filter(|g| matches!(g.phase.as_str(), "running" | "stopped"))
        else {
            return Ok(());
        };
        let members = self.members(&g)?;
        ensure!(members.len() <= 2);
        std::thread::Builder::new()
            .name("inventory-logs".into())
            .spawn(move || {
                let _permit = permit;
                let mut result = vec![];
                for m in members {
                    let Ok(manager) = m.progress.manager() else {
                        return;
                    };
                    let Ok(log) = host::logs(&m.intent, &manager) else {
                        return;
                    };
                    let Some(raw) = log["lines"].as_array() else {
                        return;
                    };
                    let lines = raw
                        .iter()
                        .filter_map(|v| reviewed(v.as_str()?).map(str::to_owned))
                        .collect();
                    result.push(Messages {
                        instance: digest(&m.intent.id),
                        lines,
                    });
                }
                let _ = api::send(&mut stream, &result, MAX);
            })?;
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn emits_only_literal_reviewed_messages() {
        assert_eq!(
            reviewed("2:M time * Server initialized"),
            Some("Server initialized")
        );
        for line in [
            "credential",
            " * Server initialized extra",
            "Ready to accept connections tcp",
            " # private",
        ] {
            assert!(reviewed(line).is_none());
        }
    }
}
