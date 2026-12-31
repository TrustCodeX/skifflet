use super::*;

fn binding(run: &str, host: u16) -> Value {
    json!({"kind":"loopback","id":digest(format!("{run}-tcp-{host}")),
        "address":"127.0.0.1","protocol":"tcp","port":host,"target":9000})
}

fn view(project: &str, service: &str, n: u8) -> Value {
    let pid = digest(project);
    let id = format!("{n:032x}");
    let sid = digest(serde_json::to_vec(&(&pid, service)).unwrap());
    json!({"outcome":"ok","phase":"running","project":project,"project_id":pid,
    "generation":format!("{:032x}",n+80),"items":[{
        "service":service,"service_id":sid,"service_revision":digest(service),
        "phase":"running","image":format!("demo/worker@sha256:{}",digest("sample")),
        "instance":id,"live_instance":id,"invocation":id,"health":"healthy",
        "requested":"do-not-export","bindings":[],
        "storage":{"secret":"do-not-export"},"args":["do-not-export"],"env":["do-not-export"]
    }]})
}

#[test]
fn overlapping_names_without_publications() -> Result<()> {
    let mut x = view("retail", "queue-7", 1);
    x["items"][0]["health"] = "none".into();
    let result = snapshot(&[x, view("billing", "queue-7", 2)], timestamp()?)?;
    let rows = &result["items"];
    assert_eq!(rows[0]["project"], "billing");
    assert_ne!(rows[0]["service_id"], rows[1]["service_id"]);
    assert_eq!(rows[1]["health"], "unknown");
    assert!(rows[0]["interface_ready"].is_null());
    assert_eq!(rows[1]["bindings"], json!([]));
    assert!(!result.to_string().contains("do-not-export"));
    Ok(())
}

#[test]
fn stopped_member_and_port_reuse() -> Result<()> {
    let mut a = view("east", "api", 1);
    let mut b = view("east", "api", 2);
    for v in [&mut a, &mut b] {
        let row = &mut v["items"][0];
        let run = field(row, "invocation")?;
        row["bindings"] = json!([binding(run,18083),binding(run,18084),
            {"kind":"internal","segment":1,"address":"10.42.1.3","id":digest(format!("{run}-net-1"))}]);
    }
    let first = snapshot(&[a], timestamp()?)?;
    let next = snapshot(&[b.clone()], timestamp()?)?;
    assert_eq!(
        first["items"][0]["service_id"],
        next["items"][0]["service_id"]
    );
    assert_eq!(next["items"][0]["bindings"].as_array().unwrap().len(), 3);
    assert_ne!(
        first["items"][0]["bindings"][0]["id"],
        next["items"][0]["bindings"][0]["id"]
    );
    b["items"][0]["live_instance"] = Value::Null;
    b["items"][0]["phase"] = "exited".into();
    let stopped = snapshot(&[b], timestamp()?)?;
    assert_eq!(stopped["items"][0]["bindings"], json!([]));
    assert_eq!(stopped["items"][0]["health"], "unknown");
    Ok(())
}

#[test]
fn reject_inconsistent_or_oversized_views() -> Result<()> {
    let a = view("east", "worker", 1);
    for (key, invalid) in [
        ("invocation", json!("")),
        ("live_instance", json!("a".repeat(32))),
        ("service_id", json!("f".repeat(64))),
        ("image", json!("latest")),
        ("bindings", json!([binding("other", 2000)])),
    ] {
        let mut b = view("west", "api", 2);
        b["items"][0][key] = invalid;
        assert!(snapshot(&[a.clone(), b], timestamp()?).is_err());
    }
    assert!(snapshot(&[a.clone(), view("west", "api", 1)], timestamp()?).is_err());
    assert!(snapshot(&[a.clone(), a.clone(), a], timestamp()?).is_err());
    assert!(snapshot(&[], timestamp()? - LIFETIME_MS).is_err());
    Ok(())
}

fn memory() -> Result<Engine> {
    let db = Connection::open_in_memory()?;
    for schema in [SQL, PROJECT_SQL, SCHEMA] {
        db.execute_batch(schema)?;
    }
    Ok(Engine {
        db,
        network: Default::default(),
        boot: "test".into(),
    })
}

fn add_project(engine: &Engine, name: &str, services: &[&str], base: u64) -> Result<String> {
    let generation = format!("{base:032x}");
    let hash = digest("image");
    let image = format!("fixture/worker@sha256:{hash}");
    let mut project = json!({"name":name,"services":{}});
    for service in services {
        project["services"][service] = json!({"image":image,"command":["private-command"]});
    }
    let model = project.to_string();
    let revision = digest(&model);
    engine.db.execute(
        "INSERT INTO oci_models VALUES(?,?)",
        params![revision, model],
    )?;
    engine.db.execute(
        "INSERT INTO oci_projects VALUES(?,?,?,'private','running',0)",
        params![generation, name, revision],
    )?;
    for (index, &service) in services.iter().enumerate() {
        let run = format!("{:032x}", base + index as u64);
        let mut intent: Intent = serde_json::from_value(json!({
            "id":run,"instance":run,"workload":service,"boot":"test",
            "profile":format!("oci@sha256:{hash}"),"network":generation,
            "fixture":"","config_digest":"","revision":format!("sha256:{hash}"),"schema":1,
            "process":{"recipe":{"container":run,"created":0,"links":{"networks":{},"ports":{}},
                "revision":revision,"epoch":"test","uid":65532,"clear_command":false,"inherit_probe":false},
                "args":["private-command"],"env":["KEY=private-value"],"cwd":"/","executable":"/bin/demo","replacement":[]}
        }))?;
        intent.options.name = Some(service.into());
        intent.config_digest = digest(intent.config());
        let progress = Progress {
            phase: "exited".into(),
            ..Default::default()
        };
        engine.db.execute(
            "INSERT INTO attempts VALUES(?,?,?,?,1)",
            params![
                run,
                service,
                serde_json::to_string(&intent)?,
                serde_json::to_string(&progress)?
            ],
        )?;
        engine.db.execute(
            "INSERT INTO oci_members VALUES(?,?,?,?,'{}',0,0,?)",
            params![generation, index, service, image, run],
        )?;
    }
    Ok(revision)
}

fn hello() -> api::Session {
    api::Session {
        version: api::VERSION,
        engine: "a".repeat(32),
        boot: "test".into(),
        capabilities: vec!["catalog".into()],
        scope: "test".into(),
        max_request: api::MAX_REQUEST,
        max_reply: api::MAX_REPLY,
    }
}

#[test]
fn scope_and_removal_leave_ledger_untouched() -> Result<()> {
    let engine = memory()?;
    let rev = add_project(&engine, "east", &["web", "mail"], 10)?;
    add_project(&engine, "west", &["web"], 20)?;
    let grant = serde_json::from_value(json!({"users":{"web":65532,"mail":65532}}))?;
    let grants = BTreeMap::from([(rev, grant)]);
    let mut session = hello();
    let count = engine.db.total_changes();
    let report = engine.catalog_view(&session, None, &grants)?;
    assert_eq!(report["items"].as_array().unwrap().len(), 2);
    assert!(!report.to_string().contains("private-"));
    assert_eq!(
        engine.catalog_view(&session, Some("west"), &grants)?["items"],
        json!([])
    );
    assert_eq!(
        engine.catalog_view(&session, Some("CAPS"), &grants)?["outcome"],
        "rejected"
    );
    session.capabilities.clear();
    assert_eq!(
        engine.catalog_view(&session, None, &grants)?["outcome"],
        "rejected"
    );
    assert_eq!(count, engine.db.total_changes());
    engine.db.execute(
        "UPDATE oci_projects SET phase='down' WHERE project='east'",
        [],
    )?;
    assert_eq!(
        engine.catalog_view(&hello(), None, &grants)?["items"],
        json!([])
    );
    Ok(())
}

#[test]
fn partial_update_requires_coverage_for_effective_service() -> Result<()> {
    let engine = memory()?;
    let old = add_project(&engine, "east", &["web", "worker"], 10)?;
    let mut candidate = engine.model(&old)?;
    candidate["services"]["worker"]["command"] = json!(["replacement"]);
    let model = candidate.to_string();
    let current = digest(&model);
    engine.db.execute(
        "INSERT INTO oci_models VALUES(?,?)",
        params![current, model],
    )?;
    engine.db.execute(
        "UPDATE oci_projects SET revision=?,phase='partial'",
        [&current],
    )?;
    let grant = || serde_json::from_value(json!({"users":{"web":65532,"worker":65532}}));
    let mut grants = BTreeMap::from([(current, grant()?)]);
    assert!(engine.catalog_view(&hello(), None, &grants).is_err());
    grants.insert(old, grant()?);
    let report = engine.catalog_view(&hello(), None, &grants)?;
    assert_eq!(report["items"].as_array().unwrap().len(), 2);
    Ok(())
}

// The two explicit tests below never run as part of a normal test suite.
#[test]
#[ignore = "requires a bounded Compose status document on stdin"]
fn shadow_status() -> Result<()> {
    use std::io::Read;
    let mut raw = vec![];
    std::io::stdin()
        .take((api::MAX_REPLY + 1) as u64)
        .read_to_end(&mut raw)?;
    ensure!(raw.len() <= api::MAX_REPLY);
    let view: Value = serde_json::from_slice(&raw)?;
    ensure!(view["version"] == json!(api::VERSION));
    let report = snapshot(&[view], timestamp()?)?;
    println!("shadow={report}");
    Ok(())
}

#[test]
#[ignore = "requires an isolated Linux mount namespace with three fresh tmpfs mounts"]
fn isolated_api() -> Result<()> {
    use std::os::unix::fs::PermissionsExt;
    use std::process::{Command, Stdio};
    let mounts = fs::read_to_string("/proc/self/mountinfo")?;
    let run = Path::new(api::SOCKET).parent().unwrap();
    let install = Path::new(BIN).parent().unwrap();
    for dir in [Path::new(BASE), run, install] {
        ensure!(mounts.lines().any(
            |line| line.split_whitespace().nth(4) == dir.to_str() && line.contains(" - tmpfs ")
        ));
        ensure!(dir.read_dir()?.next().is_none());
    }
    let first = &["sync-job", "api"];
    let second = &["api", "events_2"];
    let alpha = add_project(&memory()?, "alpha", first, 10)?;
    let beta = add_project(&memory()?, "beta", second, 20)?;
    let policy = json!({"allow_commands":false,"allow_defaults":false,"allow_terminal":false,
       "allow_oci_compose":true,"allow_private_network":true,"allow_stateful_compose":true,
       "allow_compose_mounts":true,"require_digest":true,"repositories":["fixture/worker"],
       "projects":{(alpha):{"users":{"api":65532,"sync-job":65532}},
                   (beta):{"users":{"api":65532,"events_2":65532}}}});
    let file = install.join("hub.json");
    fs::write(&file, serde_json::to_vec(&policy)?)?;
    fs::set_permissions(&file, fs::Permissions::from_mode(0o444))?;
    hub::load()?;
    // Derive the stored OCI configuration under the active syscall policy.
    let engine = memory()?;
    add_project(&engine, "alpha", first, 10)?;
    add_project(&engine, "beta", second, 20)?;
    let session = crate::session()?;
    ensure!(session.capabilities.iter().any(|c| c == "catalog"));
    let listener = UnixListener::bind(api::SOCKET)?;
    listener.set_nonblocking(true)?;
    let mut pulls = store::Pulls::default();
    let count = engine.db.total_changes();
    for (args, n) in [
        (&["catalog", "--json"][..], 4),
        (&["catalog", "--project", "alpha", "--json"][..], 2),
        (&["catalog", "--project", "unknown", "--json"][..], 0),
    ] {
        let mut child = Command::new(env::current_exe()?.with_file_name("skifflet"))
            .args(args)
            .stdout(Stdio::piped())
            .spawn()?;
        let deadline = Instant::now() + Duration::from_secs(4);
        let mut socket = loop {
            match listener.accept() {
                Ok((s, _)) => break s,
                Err(e)
                    if e.kind() == std::io::ErrorKind::WouldBlock && Instant::now() < deadline =>
                {
                    ensure!(child.try_wait()?.is_none(), "client exited");
                    thread::sleep(Duration::from_millis(5));
                }
                Err(err) => return Err(err.into()),
            }
        };
        crate::exchange(&mut socket, &session, &engine, &mut pulls)?;
        drop(socket);
        let result = child.wait_with_output()?;
        ensure!(result.status.success());
        let reply: Value = serde_json::from_slice(&result.stdout)?;
        ensure!(reply["schema"] == "skifflet.catalog.compose/v1");
        assert_eq!(reply["items"].as_array().unwrap().len(), n);
        assert!(!reply.to_string().contains("private-"));
    }
    fs::remove_file(file)?;
    assert_eq!(
        engine.compose_catalog(&session, None)?["outcome"],
        "rejected"
    );
    assert_eq!(count, engine.db.total_changes());
    Ok(())
}
