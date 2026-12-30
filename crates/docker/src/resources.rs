//! Only project references are visible, including retained named volumes.
use super::*;
use api::inventory::Entry;
use serde_json::Value;
use std::collections::{BTreeMap, BTreeSet};

pub(super) fn name(project: &str, r: &Entry) -> String {
    format!("{project}-{}-1", r.service)
}

pub(super) fn timestamp(ns: u64) -> String {
    let seconds = (ns / 1_000_000_000) as libc::time_t;
    let mut t = std::mem::MaybeUninit::uninit();
    // Linux amd64 time_t covers the full range of u64 nanoseconds.
    let t = unsafe {
        libc::gmtime_r(&seconds, t.as_mut_ptr());
        t.assume_init()
    };
    format!(
        "{:04}-{:02}-{:02}T{:02}:{:02}:{:02}.{:09}Z",
        t.tm_year + 1900,
        t.tm_mon + 1,
        t.tm_mday,
        t.tm_hour,
        t.tm_min,
        t.tm_sec,
        ns % 1_000_000_000
    )
}

pub(super) fn settings(r: &Entry) -> Value {
    let networks = r
        .details
        .networks
        .iter()
        .map(|n| (&n.name, json!({"NetworkID":n.id,"IPAddress":n.address})))
        .collect::<BTreeMap<_, _>>();
    json!({"Networks":networks})
}
pub(super) fn mounts(r: &Entry) -> Vec<Value> {
    r.details.mounts.iter().map(|m|json!({"Type":"volume","Name":m.name,"Destination":m.target,"Driver":"local","RW":m.writable})).collect()
}

fn inspect(project: &str, r: &Entry) -> Value {
    let d = &r.details;
    let running = r.exit.is_none();
    let mut state = json!({"Running":running,"Status":if running{"running"}else{"exited"}});
    if let Some(code) = r.exit {
        state["ExitCode"] = json!(code);
    }
    if running && matches!(r.health.as_str(), "healthy" | "unhealthy" | "starting") {
        state["Health"] = json!({"Status":r.health});
    }
    json!({
      "Id":r.id,"Name":format!("/{}",name(project,r)),"Image":d.config,
      "Created":timestamp(r.created.saturating_mul(1_000_000_000)),
      "Path":r.executable,"State":state,
      "Config":{"Image":r.image,"User":format!("{}:{}",d.uid,d.uid),"Tty":false,
        "Labels":{"com.docker.compose.project":project,"com.docker.compose.service":r.service}},
      "HostConfig":{"Memory":d.memory,"NanoCpus":u64::from(d.cpu_millis)*1_000_000,
        "PidsLimit":d.pids,"ReadonlyRootfs":d.readonly,"LogConfig":{"Type":"journald"}},
      "NetworkSettings":settings(r),"Mounts":mounts(r)
    })
}

fn images(s: &Snapshot) -> Vec<Value> {
    let mut rows = BTreeMap::new();
    for r in &s.entries {
        let (count, refs, manifests) = rows
            .entry(&r.details.config)
            .or_insert_with(|| (0, BTreeSet::new(), BTreeMap::new()));
        *count += 1;
        refs.insert(&r.image);
        if let Some((_, digest)) = r.image.rsplit_once('@') {
            manifests.insert(digest, r.details.compressed);
        }
    }
    rows.into_iter()
        .map(|(id, (count, refs, manifests))| {
            let size = manifests.values().sum::<u64>();
            let contents = manifests
                .into_iter()
                .map(|(digest, bytes)| {
                    json!({
                        "ID":digest,"Descriptor":{"digest":digest},"Kind":"image","Available":true,
                        "Size":{"Content":bytes,"Total":bytes},
                        "ImageData":{"Platform":{"os":"linux","architecture":"amd64"}}
                    })
                })
                .collect::<Vec<_>>();
            // CLI 29 enumerates RepoTags even for digest-only images. Give it the
            // original pinned reference in both lists without inventing a tag.
            json!({"Id":id,"RepoTags":refs,"RepoDigests":refs,"Containers":count,
            "Size":size,"Manifests":contents})
        })
        .collect()
}

fn networks(s: &Snapshot) -> Vec<Value> {
    let mut rows = BTreeMap::new();
    for n in s.entries.iter().flat_map(|r| &r.details.networks) {
        rows.insert(
            &n.id,
            json!({"Id":n.id,"Name":n.name,"Scope":"local","Internal":true,"EnableIPv4":true,
            "Driver":"bridge","Labels":{"com.docker.compose.project":s.project}}),
        );
    }
    rows.into_values().collect()
}

fn volumes(s: &Snapshot) -> Vec<Value> {
    s.volumes
        .iter()
        .map(|n| {
            json!({"Name":n,"Driver":"local","Scope":"local",
        "Labels":{"com.docker.compose.project":s.project}})
        })
        .collect()
}

fn select<'a>(s: &'a Snapshot, key: &str) -> Result<&'a Entry, u16> {
    if let Some(r) = s.entries.iter().find(|r| name(&s.project, r) == key) {
        return Ok(r);
    }
    let mut found = s
        .entries
        .iter()
        .filter(|r| !key.is_empty() && r.id.starts_with(key));
    let first = found.next().ok_or(404u16)?;
    if found.next().is_some() {
        return Err(409);
    }
    Ok(first)
}

pub(super) fn route(path: &str, query: &str, read: impl FnOnce() -> Result<Snapshot>) -> Reply {
    let unknown = || error(404, "unsupported inventory route");
    let bad = || error(400, "unsupported observation options");
    let Ok(args) = list::query_args(query) else {
        return bad();
    };
    let member = path
        .strip_prefix("/containers/")
        .and_then(|p| p.split_once('/'));
    let mut tail = usize::MAX;
    let mut live = true;
    match (path, member) {
        ("/events", _) if query.is_empty() => return unknown(),
        ("/events", _)
            if args.len() == 1
                && args
                    .get("filters")
                    .is_some_and(|f| f == r#"{"type":{"container":true}}"#) => {}
        ("/images/json", _)
            if args
                .iter()
                .all(|(k, v)| matches!(k.as_str(), "manifests" | "all") && v == "1") => {}
        ("/networks" | "/volumes", _) if args.is_empty() => {}
        (_, Some((_, "json"))) if args.is_empty() => {}
        (_, Some((_, "logs"))) => {
            for (key, value) in &args {
                match (key.as_str(), value.as_str()) {
                    ("stdout" | "stderr", "1" | "true") | ("tail", "all") => {}
                    ("tail", v) if v.bytes().all(|b| b.is_ascii_digit()) => {
                        let Ok(n) = v.parse() else { return bad() };
                        tail = n;
                    }
                    _ => return bad(),
                }
            }
            if !args.contains_key("stdout") {
                return bad();
            }
        }
        (_, Some((_, "stats"))) => {
            for (key, value) in &args {
                live = match (key.as_str(), value.as_str()) {
                    ("stream", "true" | "1") => true,
                    ("stream", "false" | "0") => false,
                    _ => return bad(),
                };
            }
        }
        ("/events" | "/images/json" | "/networks" | "/volumes", _) | (_, Some((_, "json"))) => {
            return bad()
        }
        _ => return unknown(),
    }
    let Ok(view) = read() else {
        return error(503, "inventory unavailable");
    };
    match path {
        "/events" => Reply(200, String::new(), Mode::Events(view)),
        "/images/json" => json_reply(json!(images(&view))),
        "/networks" => json_reply(json!(networks(&view))),
        "/volumes" => json_reply(json!({"Volumes":volumes(&view),"Warnings":[]})),
        _ => {
            let Some((key, operation)) = member else {
                return unknown();
            };
            let r = match select(&view, key) {
                Ok(r) => r,
                Err(code) => return error(code, "unknown or ambiguous container"),
            };
            match operation {
                "json" => json_reply(inspect(&view.project, r)),
                "logs" => stream::logs(&r.details.instance, tail)
                    .unwrap_or_else(|_| error(503, "logs unavailable")),
                "stats" if r.exit.is_some() => error(409, "container is stopped"),
                "stats" => stream::stats(r, live)
                    .unwrap_or_else(|_| error(503, "measurements unavailable")),
                _ => unknown(),
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use api::inventory::Details;

    fn view() -> Snapshot {
        Snapshot {
            project: "demo".into(),
            volumes: vec!["demo_data".into()],
            entries: ["cache", "queue"]
                .into_iter()
                .map(|service| Entry {
                    id: format!("aa{service}"),
                    image: "repo@sha256:abc".into(),
                    service: service.into(),
                    created: 10,
                    health: "healthy".into(),
                    exit: None,
                    executable: "/server".into(),
                    details: Details {
                        config: "sha256:config".into(),
                        compressed: 37,
                        instance: "private".into(),
                        ..Default::default()
                    },
                })
                .collect(),
        }
    }
    #[test]
    fn scoped_lookup() {
        let s = view();
        assert_eq!(select(&s, "aa").unwrap_err(), 409);
        assert_eq!(select(&s, "").unwrap_err(), 404);
        assert_eq!(select(&s, "aac").unwrap().service, "cache");
        assert_eq!(select(&s, "demo-cache-1").unwrap().id, "aacache");
        let data = inspect(&s.project, &s.entries[0]);
        assert!(!data.to_string().contains("private"));
        assert_eq!(data["Created"], "1970-01-01T00:00:10.000000000Z");
    }
    #[test]
    fn resources_follow_ownership() {
        let mut s = view();
        let list = images(&s);
        assert_eq!(list.len(), 1);
        assert_eq!(list[0]["Size"], 37);
        assert_eq!(list[0]["Containers"], 2);
        assert_eq!(list[0]["RepoTags"], list[0]["RepoDigests"]);
        s.entries.clear();
        assert!(images(&s).is_empty() && networks(&s).is_empty());
        assert_eq!(volumes(&s)[0]["Name"], "demo_data");
    }
    #[test]
    fn reject_before_read() {
        for (path, q) in [
            ("/containers/a/logs", "stdout=1&follow=1"),
            ("/containers/a/logs", "tail=-1&stdout=1"),
            ("/containers/a/stats", "stream=1&%73tream=false"),
            ("/containers/a/json", "size=1"),
            ("/volumes", "filters=bad"),
            ("/networks", "scope=global"),
            ("/images/json", "token=x"),
            ("/events", "since=1"),
        ] {
            assert_eq!(route(path, q, || panic!()).0, 400);
        }
    }
}
