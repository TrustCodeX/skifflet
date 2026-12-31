//! Local, read-only Compose discovery. No publisher, relay or workload runs here.
use super::*;
use std::{collections::BTreeSet, net::Ipv4Addr, time::SystemTime};

const LIFETIME_MS: u64 = 15_000;

impl Engine {
    pub(crate) fn compose_catalog(
        &self,
        session: &api::Session,
        project: Option<&str>,
    ) -> Result<Value> {
        let allowed = hub::policy().filter(|p| {
            p.allow_oci_compose && p.allow_private_network && lan::offline() && hub::current()
        });
        let Some(policy) = allowed else {
            return Ok(json!({"outcome":"rejected","reason":"catalog unavailable"}));
        };
        self.catalog_view(session, project, &policy.projects)
    }

    fn catalog_view(
        &self,
        session: &api::Session,
        project: Option<&str>,
        grants: &BTreeMap<String, hub::Grant>,
    ) -> Result<Value> {
        if !session.capabilities.iter().any(|c| c == "catalog")
            || project.is_some_and(|s| !api::compose_key(s))
        {
            return Ok(json!({"outcome":"rejected","reason":"invalid catalog request"}));
        }
        let observed = timestamp()?;
        // The controller serializes queries and reconciliation. Select the active
        // generation, never a historical row with the same project name.
        let mut stmt=self.db.prepare("SELECT project,generation FROM oci_projects WHERE phase!='down' AND (?1 IS NULL OR project=?1) ORDER BY project LIMIT 3")?;
        let active = stmt
            .query_map([project], |r| {
                Ok((r.get::<_, String>(0)?, r.get::<_, String>(1)?))
            })?
            .collect::<rusqlite::Result<Vec<_>>>()?;
        ensure!(active.len() <= 2);
        let mut views = Vec::new();
        for (name, generation) in active {
            let group = self.group(Some(&name))?.context("missing active project")?;
            ensure!(group.generation == generation && group.phase != "down");
            let Some(grant) = grants.get(&group.revision) else {
                continue;
            };
            let members = self.members(&group)?;
            let model = self.model(&group.revision)?;
            for member in &members {
                let recipe = member
                    .intent
                    .process
                    .as_ref()
                    .and_then(|p| p.recipe.as_ref())
                    .context("missing service recipe")?;
                ensure!(
                    grant.users.get(&member.name) == Some(&recipe.uid),
                    "ungranted member"
                );
                // An interrupted update can leave a mix of revisions. Unchanged
                // services may retain their original recipe after a successful apply.
                if recipe.revision != group.revision {
                    let prior = self.model(&recipe.revision)?;
                    ensure!(
                        prior["services"][&member.name] == model["services"][&member.name]
                            || grants
                                .get(&recipe.revision)
                                .and_then(|g| g.users.get(&member.name))
                                == Some(&recipe.uid),
                        "ungranted effective revision"
                    );
                }
            }
            let project_id = Self::project_id(session, &name)?;
            let rows = self.status_items(&project_id, &group, &members, false, None)?;
            for (member, row) in members.iter().zip(&rows) {
                if !row["live_instance"].is_null() {
                    let child = fields(
                        member
                            .progress
                            .events
                            .get("created")
                            .context("missing child identity")?,
                    )?;
                    host::live(&member.intent, &child, false)?;
                }
            }
            views.push(
                json!({"outcome":"ok","project":name,"project_id":project_id,"phase":group.phase,
                              "generation":generation,"items":rows}),
            );
        }
        snapshot(&views, observed)
    }
}

fn timestamp() -> Result<u64> {
    Ok(SystemTime::now()
        .duration_since(SystemTime::UNIX_EPOCH)?
        .as_millis()
        .try_into()?)
}

fn field<'a>(row: &'a Value, key: &str) -> Result<&'a str> {
    row[key].as_str().context("missing catalog field")
}

fn hash(value: &str) -> bool {
    value.len() == 64 && value.bytes().all(|b| b.is_ascii_hexdigit())
}

fn port(row: &Value, key: &str) -> Result<u16> {
    let n = row[key].as_u64().context("missing port")?;
    ensure!((1024..=65535).contains(&n));
    Ok(n as u16)
}

#[derive(Default)]
struct Seen {
    projects: BTreeSet<String>,
    services: BTreeSet<String>,
    instances: BTreeSet<String>,
    invocations: BTreeSet<String>,
    bindings: BTreeSet<String>,
    ports: BTreeSet<u16>,
}

impl Seen {
    // Only bindings produced by Network::inspect are eligible. Do not copy
    // declarations, environment, mount sources, raw events or command data.
    fn bindings(&mut self, member: &Value, invocation: &str) -> Result<Vec<Value>> {
        let mut result = Vec::new();
        let mut segments = BTreeSet::new();
        let Some(values) = member["bindings"].as_array() else {
            ensure!(member["bindings"].is_null());
            return Ok(result);
        };
        ensure!(values.len() <= 8);
        for entry in values {
            let id = field(entry, "id")?;
            ensure!(self.bindings.insert(id.into()));
            let address = field(entry, "address")?.parse::<Ipv4Addr>()?;
            let binding = match field(entry, "kind")? {
                "internal" => {
                    let segment = entry["segment"].as_u64().context("missing segment")?;
                    ensure!(segment <= 1 && segments.insert(segment));
                    ensure!(id == digest(format!("{invocation}-net-{segment}")));
                    let [a, b, c, last] = address.octets();
                    ensure!(
                        a == 10 && b == 42 && u64::from(c) == segment && (2..=7).contains(&last)
                    );
                    json!({"kind":"internal","id":id,"segment":segment,"address":address})
                }
                "loopback" => {
                    let host = port(entry, "port")?;
                    let target = port(entry, "target")?;
                    ensure!(
                        address == Ipv4Addr::LOCALHOST
                            && entry["protocol"] == "tcp"
                            && self.ports.insert(host)
                    );
                    ensure!(id == digest(format!("{invocation}-tcp-{host}")));
                    json!({"kind":"loopback","id":id,"address":address,"protocol":"tcp","port":host,"target":target})
                }
                _ => anyhow::bail!("unknown binding"),
            };
            result.push(binding);
        }
        Ok(result)
    }

    fn member(&mut self, view: &Value, row: &Value) -> Result<Value> {
        let project = field(view, "project")?;
        let project_id = field(view, "project_id")?;
        let generation = field(view, "generation")?;
        let service = field(row, "service")?;
        let service_id = field(row, "service_id")?;
        let revision = field(row, "service_revision")?;
        let invocation = field(row, "invocation")?;
        let phase = field(row, "phase")?;
        let image = field(row, "image")?
            .split_once("@sha256:")
            .context("unpinned image")?
            .1;
        ensure!(
            hash(project_id)
                && token(generation)
                && api::compose_key(service)
                && hash(revision)
                && hash(image)
        );
        ensure!(
            service_id == digest(serde_json::to_vec(&(project_id, service))?)
                && self.services.insert(service_id.into())
        );
        ensure!(token(invocation) && self.invocations.insert(invocation.into()));
        ensure!(
            !phase.is_empty()
                && phase.len() <= 32
                && phase.bytes().all(|b| b.is_ascii_lowercase() || b == b'-')
        );
        let live = row
            .get("live_instance")
            .context("missing live observation")?;
        let (health, bindings) = if live.is_null() {
            ("unknown", vec![])
        } else {
            let instance = field(row, "live_instance")?;
            ensure!(
                phase == "running"
                    && token(instance)
                    && row["instance"] == instance
                    && self.instances.insert(instance.into())
            );
            let health = row["health"]
                .as_str()
                .filter(|v| matches!(*v, "healthy" | "unhealthy" | "degraded"))
                .unwrap_or("unknown");
            (health, self.bindings(row, invocation)?)
        };
        Ok(
            json!({"project":project,"project_id":project_id,"generation":generation,
            "service":service,"service_id":service_id,"service_revision":revision,
            "image_digest":format!("sha256:{image}"),"slot":1,"phase":phase,
            "invocation":invocation,"live_instance":live,"health":health,
            "interface_ready":null,"bindings":bindings}),
        )
    }
}

fn snapshot(views: &[Value], observed: u64) -> Result<Value> {
    ensure!(views.len() <= 2);
    let mut seen = Seen::default();
    let mut items = Vec::new();
    for view in views {
        let name = field(view, "project")?;
        ensure!(
            view["outcome"] == "ok"
                && field(view, "phase")? != "down"
                && api::compose_key(name)
                && seen.projects.insert(name.into())
        );
        let rows = view["items"].as_array().context("missing status rows")?;
        ensure!(!rows.is_empty() && items.len() + rows.len() <= 6);
        for row in rows {
            items.push(seen.member(view, row)?);
        }
    }
    items.sort_by(|a, b| {
        (a["project"].as_str(), a["service"].as_str())
            .cmp(&(b["project"].as_str(), b["service"].as_str()))
    });
    let expires = observed.checked_add(LIFETIME_MS).context("invalid clock")?;
    ensure!((observed..expires).contains(&timestamp()?));
    let result = json!({"outcome":"ok","schema":"skifflet.catalog.compose/v1",
        "observed_ms":observed,"expires_ms":expires,"coverage":"authorized-projects","items":items});
    ensure!(serde_json::to_vec(&result)?.len() + 64 <= api::MAX_REPLY);
    Ok(result)
}

#[cfg(test)]
#[path = "catalog_tests.rs"]
mod tests;
