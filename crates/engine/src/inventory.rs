//! Optional read-only controller projection. No client-selected subject or operation.
use super::*;
use api::inventory::{Details, Messages, Network, LOGS};
#[path = "counters.rs"]
mod counters;
#[path = "messages.rs"]
mod messages;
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
        Ok(Some((
            Self::bind_projection(Path::new(SOCKET), UID)?,
            project,
        )))
    }
    pub(crate) fn log_listener(&self) -> Result<UnixListener> {
        Self::bind_projection(Path::new(LOGS), UID)
    }
    pub(super) fn bind_projection(path: &Path, uid: u32) -> Result<UnixListener> {
        let parent = path
            .parent()
            .context("reader directory")?
            .symlink_metadata()?;
        ensure!(
            parent.is_dir()
                && parent.uid() == 0
                && parent.gid() == uid
                && parent.mode() & 0o7777 == 0o750
        );
        if path.try_exists()? {
            let old = path.symlink_metadata()?;
            ensure!(old.file_type().is_socket() && old.uid() == 0);
            fs::remove_file(path)?;
        }
        let listener = UnixListener::bind(path)?;
        listener.set_nonblocking(true)?;
        chown(path, None, Some(uid))?;
        fs::set_permissions(path, fs::Permissions::from_mode(0o660))?;
        Ok(listener)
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
                volumes: self.project_volumes(project)?,
                entries,
            },
            MAX,
        )
    }

    fn project_volumes(&self, project: &str) -> Result<Vec<String>> {
        let mut q = self
            .db
            .prepare("SELECT name,id FROM oci_volumes WHERE project=? ORDER BY name LIMIT 17")?;
        let mut rows = q.query([project])?;
        let mut result = vec![];
        while let Some(row) = rows.next()? {
            let name: String = row.get(0)?;
            let v = volume::lookup(self, &name)?.context("missing volume")?;
            ensure!(result.len() < 16 && v.id == row.get::<_, String>(1)?);
            v.verify()?;
            result.push(name);
        }
        Ok(result)
    }

    fn inventory(&self, project: &str) -> Result<Vec<Entry>> {
        let Some(group) = self.group(Some(project))?.filter(|g| g.phase != "down") else {
            return Ok(vec![]);
        };
        ensure!(
            matches!(group.phase.as_str(), "running" | "stopped"),
            "project in transition"
        );
        let model = self.model(&group.revision)?;
        let networks = model["networks"].as_object().context("networks")?;
        let mut entries = Vec::new();
        for m in self.members(&group)? {
            let process = m.intent.process.as_ref().context("process")?;
            let recipe = process.recipe.as_ref().context("recipe")?;
            ensure!(
                recipe.links.ports.is_empty(),
                "published ports not supported"
            );
            let mut sample = None;
            let exit = if group.phase == "stopped" || m.halted {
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
                sample = counters::read(&m.intent, child["pid"].parse()?).ok();
                host::live(&m.intent, &child, false)?;
                None
            };
            let (config, compressed) = store::summary(&m.intent.profile)?;
            let mut view = m.progress.view(&m.intent);
            self.network.inspect(&m.intent, &mut view);
            let mut attached = vec![];
            for index in recipe.links.networks.keys() {
                let (_, net) = networks.iter().nth(*index as usize).context("segment")?;
                let name = net["name"].as_str().context("network name")?.to_owned();
                let address = view["network"]["bindings"]
                    .as_array()
                    .and_then(|a| a.iter().find(|b| b["segment"] == *index))
                    .and_then(|b| b["address"].as_str())
                    .map(str::to_owned);
                ensure!(address.is_some() || exit.is_some());
                attached.push(Network {
                    id: digest(format!("{}:network:{name}", group.generation)),
                    name,
                    address,
                });
            }
            let options = &m.intent.options;
            entries.push(Entry {
                details: Details {
                    instance: digest(&m.intent.id),
                    config,
                    compressed,
                    uid: recipe.uid,
                    cpu_millis: options.cpu_millis,
                    memory: u64::from(options.memory_mib) << 20,
                    pids: options.pids,
                    readonly: !m.intent.mounts.as_ref().is_some_and(|x| x.writable()),
                    mounts: m
                        .intent
                        .mounts
                        .as_ref()
                        .map(|x| x.inventory())
                        .unwrap_or_default(),
                    networks: attached,
                    sample,
                },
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
