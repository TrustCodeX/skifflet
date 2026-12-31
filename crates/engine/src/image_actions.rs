//! Serialized by the controller alongside job admission and image publication.
use super::*;
use api::jobs::ImageAction;

struct Image {
    entry: &'static hub::Entry,
    revision: String,
    id: String,
    tags: Vec<String>,
    bytes: u64,
    users: usize,
}

fn display(source: &str) -> &str {
    source.strip_prefix("library/").unwrap_or(source)
}

fn id_prefix(source: &str) -> Option<&str> {
    let raw = source.strip_prefix("sha256:").unwrap_or(source);
    ((12..=64).contains(&raw.len())
        && raw
            .bytes()
            .all(|b| b.is_ascii_hexdigit() && !b.is_ascii_uppercase()))
    .then_some(raw)
}

impl Image {
    fn repo(&self) -> &str {
        self.entry.source.split_once(':').unwrap().0
    }
    fn matches(&self, source: &str, canonical: Option<&str>) -> bool {
        if let Some(prefix) = id_prefix(source) {
            return self
                .id
                .strip_prefix("sha256:")
                .is_some_and(|id| id.starts_with(prefix));
        }
        canonical.is_some_and(|s| {
            self.tags.iter().any(|tag| tag == s)
                || s.split_once('@') == Some((self.repo(), &self.revision))
        })
    }
    fn summary(&self) -> Value {
        let tags = self.tags.iter().map(|s| display(s)).collect::<Vec<_>>();
        let digest = format!("{}@{}", display(self.repo()), self.revision);
        json!({"Id":self.id,"RepoTags":tags,"RepoDigests":[digest],
            "Size":self.bytes,"Containers":self.users,
            "Manifests":[{"ID":self.revision,"Descriptor":{"digest":self.revision},
                "Kind":"image","Available":true,"Size":{"Content":self.bytes,"Total":self.bytes},
                "ImageData":{"Platform":{"os":"linux","architecture":"amd64"}}}]})
    }
    fn protected(&self, e: &Engine) -> Result<bool> {
        Ok(self.users > 0 || e.references_image(&self.revision)?)
    }
    fn verify(&self) -> Result<()> {
        ensure!(store::cached(&self.entry.key)?.is_some(), "missing image");
        Ok(())
    }
}

fn snapshot(jobs: &[Job], tags: &hub::Tags) -> Result<Vec<Image>> {
    let mut rows = Vec::new();
    for entry in hub::entries() {
        if !store::location(&entry.key)?.try_exists()? {
            continue;
        }
        let revision = profile::revision(&entry.key)?;
        let (id, bytes) = store::summary(&entry.key)?;
        ensure!(entry.source.split_once(':').is_some() && !entry.source.contains('@'));
        rows.push(Image {
            entry,
            id,
            bytes,
            users: jobs.iter().filter(|j| j.revision == revision).count(),
            revision,
            tags: tags
                .iter()
                .filter(|(_, key)| **key == entry.key)
                .map(|(tag, _)| tag.clone())
                .collect(),
        });
    }
    ensure!(
        rows.iter().map(|r| r.tags.len()).sum::<usize>() == tags.len(),
        "missing tagged content"
    );
    rows.sort_by(|a, b| a.revision.cmp(&b.revision));
    Ok(rows)
}

fn ok(data: Value) -> Value {
    json!({"status":200,"data":data})
}

fn prune(e: &Engine, images: &[Image]) -> Result<Value> {
    let mut eligible = vec![];
    for row in images {
        if row.tags.is_empty() && !row.protected(e)? {
            row.verify()?;
            eligible.push(row);
        }
    }
    let mut deleted = vec![];
    let mut bytes = 0;
    for row in eligible {
        store::retire(&row.entry.key)?;
        deleted.push(json!({"Deleted":row.id}));
        bytes += row.bytes;
    }
    Ok(ok(json!({"ImagesDeleted":deleted,"SpaceReclaimed":bytes})))
}

pub(super) fn apply(e: &Engine, jobs: &[Job], action: ImageAction) -> Result<Value> {
    use ImageAction::*;
    let mut tags = hub::tags()?;
    let images = snapshot(jobs, &tags)?;
    let source = match &action {
        List => {
            return Ok(ok(json!(images
                .iter()
                .map(Image::summary)
                .collect::<Vec<_>>())))
        }
        Prune => return prune(e, &images),
        Inspect { source } | Tag { source, .. } | Remove { source } => source,
    };
    let host = hub::policy().context("missing host policy")?;
    let canonical = host.canonical(source).ok();
    let mut matches = images
        .iter()
        .filter(|r| r.matches(source, canonical.as_deref()));
    let Some(row) = matches.next() else {
        return Ok(json!({"status":404}));
    };
    let conflict = json!({"status":409});
    if matches.next().is_some() {
        return Ok(conflict);
    }
    let key = &row.entry.key;
    match action {
        Inspect { .. } => {
            let info = store::inspect(key, e)?;
            ensure!(info["outcome"] == "ok" && info["config_digest"] == row.id);
            let diffs = info["layers"]
                .as_array()
                .context("layers")?
                .iter()
                .map(|layer| &layer["diff_id"])
                .collect::<Vec<_>>();
            let mut data = row.summary();
            data["Os"] = json!("linux");
            data["Architecture"] = json!("amd64");
            data["RootFS"] = json!({"Type":"layers","Layers":diffs});
            data["Descriptor"] = json!({"digest":row.revision,"size":row.entry.admission.size});
            Ok(ok(data))
        }
        Tag { target, .. } => {
            let Ok(target) = host.canonical(&target) else {
                return Ok(json!({"status":403}));
            };
            if !hub::same_repository(&row.entry.source, &target) || target.starts_with("localhost/")
            {
                return Ok(json!({"status":403}));
            }
            if let Some(previous) = tags.get(&target) {
                if previous != key {
                    return Ok(conflict);
                }
            } else {
                if tags.len() >= 32 {
                    return Ok(conflict);
                }
                row.verify()?;
                hub::bind(&target, key.clone())?;
            }
            Ok(json!({"status":201}))
        }
        Remove { source } => {
            if row.protected(e)? {
                return Ok(conflict);
            }
            let selected = canonical
                .as_deref()
                .filter(|t| id_prefix(&source).is_none() && tags.get(*t) == Some(key));
            if selected.is_none() && row.tags.len() > 1 {
                return Ok(conflict);
            }
            row.verify()?;
            let mut changes = vec![];
            if let Some(name) = selected.or_else(|| row.tags.first().map(String::as_str)) {
                ensure!(tags.remove(name).as_ref() == Some(key));
                hub::save_tags(&tags)?;
                changes.push(json!({"Untagged":display(name)}));
            }
            if row.tags.len() <= 1 {
                store::retire(key)?;
                changes.push(json!({"Deleted":row.id}));
            }
            Ok(ok(Value::Array(changes)))
        }
        _ => unreachable!(),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn strict_id_prefix() {
        for value in [
            "",
            "abc",
            "sha256:aaaa",
            "sha256:AAAAAAAAAAAA",
            "../0123456789ab",
            "deadbeef1234:tag",
        ] {
            assert!(id_prefix(value).is_none());
        }
        assert_eq!(id_prefix("0123456789ab"), Some("0123456789ab"));
        assert_eq!(id_prefix("sha256:0123456789ab"), Some("0123456789ab"));
    }
}
