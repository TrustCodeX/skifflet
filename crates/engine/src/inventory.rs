//! Optional read-only controller projection. No client-selected subject or operation.
use super::*;
use api::inventory::{Entry, Snapshot, MAX, SOCKET, UID};
use std::os::unix::fs::{chown, FileTypeExt, PermissionsExt};

fn project_name(s: &str) -> bool {
    (1..=63).contains(&s.len())
        && s.bytes().enumerate().all(|(i, c)| {
            c.is_ascii_lowercase() || c.is_ascii_digit() || (i > 0 && matches!(c, b'-' | b'_'))
        })
}

impl Engine {
    pub(crate) fn inventory_listener(&self) -> Result<Option<(UnixListener, String)>> {
        let Some(project) = std::env::var_os("SKIFFLET_INVENTORY_PROJECT") else {
            return Ok(None);
        };
        let project = project
            .into_string()
            .ok()
            .filter(|s| project_name(s))
            .context("invalid inventory project")?;
        let path = Path::new(SOCKET);
        let parent = path
            .parent()
            .context("reader directory")?
            .symlink_metadata()?;
        ensure!(
            parent.is_dir()
                && parent.uid() == 0
                && parent.gid() == UID
                && parent.mode() & 0o7777 == 0o750
        );
        if path.try_exists()? {
            let old = path.symlink_metadata()?;
            ensure!(old.file_type().is_socket() && old.uid() == 0);
            fs::remove_file(path)?;
        }
        let listener = UnixListener::bind(path)?;
        listener.set_nonblocking(true)?;
        chown(path, None, Some(UID))?;
        fs::set_permissions(path, fs::Permissions::from_mode(0o660))?;
        Ok(Some((listener, project)))
    }

    pub(crate) fn serve_inventory(&self, listener: &UnixListener, project: &str) -> Result<()> {
        let mut stream = match listener.accept() {
            Ok((s, _)) => s,
            Err(e) if e.kind() == std::io::ErrorKind::WouldBlock => return Ok(()),
            Err(e) => return Err(e.into()),
        };
        if api::require_uid(&stream, UID).is_err() {
            return Ok(());
        }
        // Never wait for the reader in the reconciliation loop. A partial frame fails closed.
        stream.set_nonblocking(true)?;
        let entries = self.inventory(project)?;
        api::send(
            &mut stream,
            &Snapshot {
                project: project.into(),
                entries,
            },
            MAX,
        )
    }

    fn inventory(&self, project: &str) -> Result<Vec<Entry>> {
        let Some(group) = self.group(Some(project))?.filter(|g| g.phase != "down") else {
            return Ok(vec![]);
        };
        ensure!(
            matches!(group.phase.as_str(), "running" | "stopped"),
            "project in transition"
        );
        let mut entries = Vec::new();
        for m in self.members(&group)? {
            let process = m.intent.process.as_ref().context("process")?;
            let recipe = process.recipe.as_ref().context("recipe")?;
            ensure!(
                recipe.links.ports.is_empty(),
                "published ports not supported"
            );
            let exit = if group.phase == "stopped" {
                ensure!(m.progress.clean && m.progress.phase == "exited");
                Some(
                    m.progress
                        .result
                        .as_ref()
                        .and_then(|r| r["code"].as_i64())
                        .context("exit unavailable")?,
                )
            } else {
                ensure!(m.running(self), "unresolved member");
                let child = fields(
                    m.progress
                        .events
                        .get("created")
                        .context("missing process")?,
                )?;
                host::live(&m.intent, &child, false)?;
                None
            };
            entries.push(Entry {
                id: digest(format!("skifflet:container:{}", recipe.container)),
                service: m.name.clone(),
                image: m.image.clone(),
                executable: format!("/{}", process.executable.trim_start_matches('/')),
                created: recipe.created,
                health: m.health(self).into(),
                exit,
            });
        }
        Ok(entries)
    }
}

#[cfg(test)]
mod tests {
    #[test]
    fn explicit_project_only() {
        assert!(super::project_name("inventory-demo"));
        for name in ["", "*", "../other", "x,y", "_all", "demo\n"] {
            assert!(!super::project_name(name));
        }
    }
}
