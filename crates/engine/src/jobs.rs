//! Standalone, single-invocation objects. The stored ID survives cleanup of runtime files.
use super::*;
use api::jobs::{Action, Request, MAX, SOCKET, UID};
use std::sync::mpsc::{sync_channel, Receiver};

const ENABLE: &str = "/run/skifflet-v0250/execution-enabled";
const SQL: &str = "
CREATE TABLE IF NOT EXISTS standalone(
 id TEXT PRIMARY KEY,name TEXT NOT NULL,image TEXT NOT NULL,argv TEXT NOT NULL,created INTEGER NOT NULL,
 invocation TEXT UNIQUE REFERENCES attempts(id),retired INTEGER NOT NULL DEFAULT 0);
CREATE UNIQUE INDEX IF NOT EXISTS standalone_name ON standalone(name) WHERE retired=0;";

pub(crate) struct Jobs {
    image: String,
    inbox: Receiver<(Instant, UnixStream, Request)>,
}
struct Job {
    id: String,
    name: String,
    image: String,
    argv: Vec<String>,
    created: u64,
    invocation: Option<String>,
}

fn allowed(argv: &[String]) -> bool {
    matches!(
        argv.iter()
            .map(String::as_str)
            .collect::<Vec<_>>()
            .as_slice(),
        ["echo", "skifflet"] | ["id", "-u"] | ["true"] | ["false"] | ["sleep", "8"]
    )
}
fn valid(name: &str) -> bool {
    (2..=63).contains(&name.len())
        && name.as_bytes()[0].is_ascii_lowercase()
        && name
            .bytes()
            .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b"-_".contains(&b))
}
fn enabled() -> Result<bool> {
    match fs::symlink_metadata(ENABLE) {
        Ok(m) => {
            ensure!(m.is_file() && m.uid() == 0 && m.mode() & 0o7777 == 0o400 && m.len() == 0);
            Ok(true)
        }
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(false),
        Err(e) => Err(e.into()),
    }
}
fn intent(job: &Job) -> Result<Intent> {
    ensure!(allowed(&job.argv));
    let key = store::resolve(&job.image).context("missing image")?;
    let mut i = Intent::new(&format!("job-{}", &job.id[..24]), key, None)?;
    i.options.cpu_millis = 1000;
    i.options.validate()?;
    i.process = Some(store::process(key, &job.argv, false, &i.options)?);
    i.config_digest = digest(i.config());
    Ok(i)
}

impl Engine {
    pub(crate) fn jobs_listener(&self) -> Result<Option<Jobs>> {
        let Some(image) = env::var_os("SKIFFLET_JOB_IMAGE") else {
            return Ok(None);
        };
        let policy = hub::policy().context("job policy")?;
        let image = policy.canonical(image.to_str().context("image")?)?;
        ensure!(
            image.contains("@sha256:")
                && hub::current()
                && policy.allow_commands
                && !policy.allow_private_network
                && !policy.allow_terminal
                && !policy.allow_oci_compose
        );
        self.db.execute_batch(SQL)?;
        let listener = Self::bind_projection(Path::new(SOCKET), UID)?;
        listener.set_nonblocking(false)?;
        let (tx, inbox) = sync_channel(8);
        thread::Builder::new()
            .name("standalone".into())
            .spawn(move || {
                for conn in listener.incoming() {
                    let Ok(mut s) = conn else { continue };
                    if api::require_uid(&s, UID).is_err() {
                        continue;
                    }
                    let now = Instant::now();
                    if let Ok(req) = api::receive(&mut s, MAX, now + Duration::from_millis(500)) {
                        let _ = tx.try_send((now, s, req));
                    }
                }
            })?;
        Ok(Some(Jobs { image, inbox }))
    }
    fn jobs(&self, scope: &str) -> Result<Vec<Job>> {
        let mut stmt=self.db.prepare("SELECT id,name,image,argv,invocation,created FROM standalone WHERE retired=0 ORDER BY rowid LIMIT 3")?;
        let mut rows = stmt.query([])?;
        let mut jobs = vec![];
        while let Some(row) = rows.next()? {
            let j = Job {
                id: row.get(0)?,
                name: row.get(1)?,
                image: row.get(2)?,
                argv: serde_json::from_str(&row.get::<_, String>(3)?)?,
                invocation: row.get(4)?,
                created: row.get(5)?,
            };
            ensure!(
                j.image == scope
                    && j.id.len() == 64
                    && j.id.bytes().all(|b| b.is_ascii_hexdigit())
                    && valid(&j.name)
                    && allowed(&j.argv)
            );
            jobs.push(j);
        }
        ensure!(jobs.len() <= 2);
        Ok(jobs)
    }

    fn job_view(&self, j: &Job, output: bool) -> Result<Value> {
        let mut view = json!({"status":200,"id":j.id,"name":j.name,"image":j.image,"argv":j.argv,"state":"created","created":j.created});
        if let Some(id) = &j.invocation {
            let (i, p) = self.load(id)?.context("missing attempt")?;
            ensure!(
                i.workload == format!("job-{}", &j.id[..24])
                    && j.image.ends_with(&format!("@{}", i.revision))
            );
            ensure!(!matches!(
                p.phase.as_str(),
                "unknown" | "quarantine" | "interrupted"
            ));
            view["state"] = json!(if p.phase == "exited" {
                "exited"
            } else if p.phase == "running" {
                "running"
            } else {
                "starting"
            });
            view["clean"] = json!(p.clean);
            if let Some(result) = &p.result {
                ensure!(result["source"] == "main" && result["kind"] == "exited");
                view["code"] = json!(result["code"].as_i64().context("exit code")?);
                if output {
                    let expected = match j.argv[0].as_str() {
                        "echo" => Some("skifflet"),
                        "id" => Some("65532"),
                        _ => None,
                    };
                    if let Some(line) = expected {
                        let log = host::logs(&i, &p.manager()?)?;
                        if log["lines"]
                            .as_array()
                            .context("lines")?
                            .iter()
                            .any(|v| v == line)
                        {
                            view["stdout"] = json!(format!("{line}\n"));
                        }
                    } else {
                        view["stdout"] = json!("");
                    }
                }
            }
        }
        Ok(view)
    }
}

impl Jobs {
    pub(crate) fn tick(&self, e: &Engine, pulls: &mut store::Pulls) {
        let Ok((at, mut s, req)) = self.inbox.try_recv() else {
            return;
        };
        if at.elapsed() > Duration::from_secs(4) {
            return;
        }
        let reply = self.apply(e, pulls, req).unwrap_or_else(|err| {
            eprintln!("standalone request failed: {err:#}");
            json!({"status":503})
        });
        if s.set_nonblocking(true).is_ok() {
            let _ = api::send(&mut s, &reply, MAX);
        }
    }

    fn apply(&self, e: &Engine, pulls: &mut store::Pulls, req: Request) -> Result<Value> {
        ensure!(hub::current());
        let granted = |image: &str| {
            hub::policy().and_then(|p| p.canonical(image).ok()).as_ref() == Some(&self.image)
        };
        let jobs = e.jobs(&self.image)?;
        let denied = json!({"status":403});
        let conflict = json!({"status":409});
        match req {
            Request::Pull { image, poll } => {
                if enabled()? || !jobs.is_empty() || !granted(&image) {
                    return Ok(denied);
                }
                let result = pulls.request(&self.image, poll.as_deref())?;
                Ok(match result["outcome"].as_str() {
                    Some("ok")
                        if self.image.ends_with(&format!(
                            "@{}",
                            result["digest"].as_str().context("digest")?
                        )) =>
                    {
                        json!({"status":200,"digest":result["digest"]})
                    }
                    Some("pending") => json!({"status":202,"poll":result["pull"]}),
                    Some("conflict") => conflict,
                    _ => json!({"status":503}),
                })
            }
            Request::Create { image, name, argv } => {
                if !enabled()? || !granted(&image) || !allowed(&argv) {
                    return Ok(denied);
                }
                if store::resolve(&self.image).is_none() {
                    return Ok(json!({"status":404}));
                }
                let id = digest(uuid()?);
                let name = name.unwrap_or_else(|| format!("job-{}", &id[..12]));
                if !valid(&name) {
                    return Ok(denied);
                }
                if jobs.len() >= 2 || jobs.iter().any(|j| j.name == name) {
                    return Ok(conflict);
                }
                let job = Job {
                    id,
                    name,
                    image: self.image.clone(),
                    argv,
                    invocation: None,
                    created: std::time::SystemTime::now()
                        .duration_since(std::time::UNIX_EPOCH)?
                        .as_secs(),
                };
                // Verify the same root, process and limits now and again on start.
                intent(&job)?;
                e.db.execute(
                    "INSERT INTO standalone(id,name,image,argv,created) VALUES(?,?,?,?,?)",
                    params![
                        job.id,
                        job.name,
                        job.image,
                        serde_json::to_string(&job.argv)?,
                        job.created
                    ],
                )?;
                Ok(json!({"status":201,"id":job.id}))
            }
            Request::List => {
                let rows = jobs
                    .iter()
                    .map(|j| e.job_view(j, false))
                    .collect::<Result<Vec<_>>>()?;
                Ok(json!({"status":200,"rows":rows}))
            }
            Request::Member { action, target } => {
                if target.is_empty() {
                    return Ok(denied);
                }
                let mut ids = jobs.iter().filter(|j| j.id.starts_with(&target));
                let j = if let Some(j) = jobs.iter().find(|j| j.name == target) {
                    j
                } else if let Some(j) = ids.next() {
                    if ids.next().is_some() {
                        return Ok(conflict);
                    }
                    j
                } else {
                    return Ok(json!({"status":404}));
                };
                match action {
                    Action::Inspect | Action::Output => e.job_view(j, action == Action::Output),
                    Action::Remove => {
                        if j.invocation.is_some() && e.job_view(j, false)?["clean"] != true {
                            return Ok(conflict);
                        }
                        ensure!(
                            e.db.execute(
                                "UPDATE standalone SET retired=1 WHERE id=? AND retired=0",
                                [&j.id]
                            )? == 1
                        );
                        Ok(json!({"status":204}))
                    }
                    Action::Start => {
                        if !enabled()? {
                            return Ok(denied);
                        }
                        if j.invocation.is_some() || e.active()?.len() >= profile::capacity() {
                            return Ok(conflict);
                        }
                        ensure!(fs2_available()? > 1 << 30);
                        let i = intent(j)?;
                        let tx = e.db.unchecked_transaction()?;
                        let progress = Progress {
                            phase: "requested".into(),
                            remove: true,
                            ..Default::default()
                        };
                        tx.execute(
                            "INSERT INTO attempts(id,name,intent,progress) VALUES(?,?,?,?)",
                            params![
                                i.id,
                                i.workload,
                                serde_json::to_string(&i)?,
                                serde_json::to_string(&progress)?
                            ],
                        )?;
                        ensure!(tx.execute("UPDATE standalone SET invocation=? WHERE id=? AND invocation IS NULL",params![i.id,j.id])?==1);
                        tx.commit()?;
                        Ok(json!({"status":202,"id":j.id}))
                    }
                }
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn literal_commands_and_names() {
        assert!(allowed(&["echo".into(), "skifflet".into()]));
        assert!(!allowed(&["sh".into(), "-c".into(), "id".into()]));
        assert!(!allowed(&["echo".into(), "other".into()]));
        assert!(valid("job-1"));
        for name in ["", "../x", "a/b", "/var/run", "-a"] {
            assert!(!valid(name));
        }
    }
}
