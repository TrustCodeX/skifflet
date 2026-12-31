//! Dedicated Docker CLI profile with bounded request bodies and one request per socket.
use super::*;
use api::jobs::{Action, Mount, Request, Resources, Restart};
use serde_json::Value;
use std::collections::BTreeMap;

struct Http {
    method: String,
    path: String,
    args: BTreeMap<String, String>,
    body: Vec<u8>,
    upgrade: bool,
}
fn receive(s: &mut UnixStream) -> Result<Http> {
    let mut buf = [0u8; 16384];
    let mut used = 0;
    let until = Instant::now() + Duration::from_secs(3);
    let mut read = |buf: &mut [u8]| -> Result<usize> {
        s.set_read_timeout(Some(until.saturating_duration_since(Instant::now())))?;
        let n = s.read(buf)?;
        ensure!(n > 0);
        Ok(n)
    };
    let end = loop {
        used += read(&mut buf[used..])?;
        if let Some(pos) = buf[..used].windows(4).position(|b| b == b"\r\n\r\n") {
            break pos;
        }
        ensure!(used < 8192);
    };
    ensure!(end < 8192 && buf[..end].is_ascii());
    let mut lines = std::str::from_utf8(&buf[..end])?.split("\r\n");
    let mut start = lines.next().context("start")?.split(' ');
    let method = start.next().context("method")?.to_owned();
    let target = start.next().context("target")?;
    ensure!(
        start.next() == Some("HTTP/1.1")
            && start.next().is_none()
            && !target.chars().any(char::is_control)
    );
    let (path, query) = target.split_once('?').unwrap_or((target, ""));
    let path = path.to_owned();
    let args = list::query_args(query)?;
    let mut h = BTreeMap::new();
    for row in lines {
        let (k, v) = row.split_once(':').context("header")?;
        ensure!(
            k.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'-')
                && !v.chars().any(char::is_control)
        );
        let key = k.to_ascii_lowercase();
        ensure!(matches!(
            key.as_str(),
            "host"
                | "user-agent"
                | "content-type"
                | "content-length"
                | "accept-encoding"
                | "connection"
                | "upgrade"
                | "x-registry-auth"
        ));
        ensure!(h.insert(key, v.trim()).is_none());
    }
    ensure!(h.get("host").is_some_and(|v| !v.is_empty()));
    if let Some(auth) = h.get("x-registry-auth") {
        // CLI 29 encodes an empty JSON object even for an anonymous pull.
        ensure!(method == "POST" && path == "/v1.56/images/create" && *auth == "e30=");
    }
    let upgrade = h.contains_key("upgrade");
    if upgrade {
        ensure!(
            h["upgrade"] == "tcp"
                && h.get("connection") == Some(&"Upgrade")
                && (path.ends_with("/attach")
                    || (path.starts_with("/v1.56/exec/") && path.ends_with("/start")))
        );
    } else {
        ensure!(h
            .get("connection")
            .is_none_or(|v| v.eq_ignore_ascii_case("close")));
    }
    let size = h.get("content-length").unwrap_or(&"0").parse::<usize>()?;
    if size > 0 {
        ensure!(
            method == "POST"
                && (path == "/v1.56/containers/create"
                    || (path.starts_with("/v1.56/containers/") && path.ends_with("/exec"))
                    || (path.starts_with("/v1.56/exec/") && path.ends_with("/start") && upgrade))
                && h.get("content-type") == Some(&"application/json")
        );
    }
    ensure!(size <= 8192 && used <= end + 4 + size);
    while used < end + 4 + size {
        used += read(&mut buf[used..end + 4 + size])?;
    }
    Ok(Http {
        method,
        path,
        args,
        body: buf[end + 4..used].to_vec(),
        upgrade,
    })
}

// Count structural separators before comparing the entire parsed object.
// serde_json otherwise collapses duplicates, including escaped spellings.
fn unique(raw: &[u8], v: &Value) -> bool {
    fn keys(v: &Value) -> usize {
        match v {
            Value::Object(o) => o.len() + o.values().map(keys).sum::<usize>(),
            Value::Array(a) => a.iter().map(keys).sum(),
            _ => 0,
        }
    }
    let (mut quoted, mut escape, mut count) = (false, false, 0);
    for b in raw {
        if escape {
            escape = false;
            continue;
        }
        match b {
            b'\\' if quoted => escape = true,
            b'"' => quoted = !quoted,
            b':' if !quoted => count += 1,
            _ => (),
        }
    }
    keys(v) == count
}

fn parse_port(value: &str) -> Result<u16> {
    let port = value.parse::<u16>()?;
    ensure!(port >= 1024 && value == port.to_string());
    Ok(port)
}

fn bindings(ports: &[api::jobs::Port]) -> (Value, Value) {
    let mut bindings = json!({});
    let mut exposed = json!({});
    for p in ports {
        let key = format!("{}/tcp", p.target);
        bindings[&key] = json!([{"HostIp":"127.0.0.1","HostPort":p.host.to_string()}]);
        exposed[key] = json!({});
    }
    (bindings, exposed)
}

fn run_resources(v: &Value, defaults: &mut Value) -> Result<Resources> {
    let mut resources = Resources::default();
    if !v["Env"].is_null() {
        resources.env = serde_json::from_value(v["Env"].clone())?;
        api::Launch {
            env: resources.env.clone(),
            ..Default::default()
        }
        .validate()?;
        defaults["Env"] = v["Env"].clone();
    }
    let binds = &v["HostConfig"]["Binds"];
    if !binds.is_null() {
        let specs: Vec<String> = serde_json::from_value(binds.clone())?;
        ensure!((1..=2).contains(&specs.len()));
        for spec in specs {
            let (name, path) = spec.split_once(':').context("named volume required")?;
            let (target, mode) = path.split_once(':').unwrap_or((path, "rw"));
            ensure!(
                (1..=63).contains(&name.len())
                    && name.as_bytes()[0].is_ascii_alphanumeric()
                    && name.bytes().all(|c| c.is_ascii_lowercase()
                        || c.is_ascii_digit()
                        || b"-_".contains(&c))
                    && matches!(target, "/data" | "/assets")
                    && matches!(mode, "rw" | "ro")
            );
            resources.volumes.push(Mount {
                name: name.into(),
                target: target.into(),
                readonly: mode == "ro",
            });
        }
        defaults["HostConfig"]["Binds"] = binds.clone();
    }
    let map = v["HostConfig"]["PortBindings"]
        .as_object()
        .context("ports")?;
    if !map.is_empty() {
        ensure!(map.len() <= 2 && v["HostConfig"]["NetworkMode"] == "default");
        for (key, items) in map {
            let target = parse_port(key.strip_suffix("/tcp").context("TCP only")?)?;
            let host = parse_port(items[0]["HostPort"].as_str().context("explicit port")?)?;
            resources.ports.push(api::jobs::Port { host, target });
        }
        // Rebuild the entire allowed shape. The final equality check excludes
        // extra addresses, wildcard bindings, unknown keys and missing exposures.
        let (published, exposed) = bindings(&resources.ports);
        defaults["HostConfig"]["PortBindings"] = published;
        defaults["ExposedPorts"] = exposed;
    }
    ensure!(resources.distinct());
    Ok(resources)
}

fn restart_policy(value: Restart) -> Value {
    let (name, count) = match value {
        Restart::No => ("no", 0),
        Restart::UnlessStopped => ("unless-stopped", 0),
        Restart::OnFailure(n) => ("on-failure", n),
    };
    json!({"Name":name,"MaximumRetryCount":count})
}

fn create(body: &[u8], name: Option<String>, peer: u32) -> Result<Request> {
    let mut v: Value = serde_json::from_slice(body)?;
    ensure!(unique(body, &v));
    let obj = v.as_object_mut().context("object")?;
    let image = serde_json::from_value(obj.remove("Image").context("image")?)?;
    let argv = serde_json::from_value(obj.remove("Cmd").context("command")?)?;
    let attached = obj.remove("AttachStdout").context("stdout")?;
    ensure!(attached.is_boolean() && obj.remove("AttachStderr") == Some(attached.clone()));
    let mut defaults: Value = serde_json::from_str(include_str!("create-defaults.json"))?;
    let terminal = if v["Tty"] == true {
        ensure!(attached == true);
        for key in ["Tty", "OpenStdin", "StdinOnce", "AttachStdin"] {
            defaults[key] = json!(true);
        }
        let size = dimensions(&v["HostConfig"]["ConsoleSize"])?;
        defaults["HostConfig"]["ConsoleSize"] = json!(size);
        Some(size)
    } else {
        None
    };
    if matches!(v["User"].as_str(), Some("65532" | "65532:65532")) {
        defaults["User"] = v["User"].clone();
    }
    if v["HostConfig"]["ReadonlyRootfs"] == true {
        defaults["HostConfig"]["ReadonlyRootfs"] = json!(true);
    }
    // Docker uses zero for an omitted limit. Never round or truncate.
    let mut limit = |name: &str, unit: u64| -> Result<Option<u16>> {
        let raw = v["HostConfig"][name]
            .as_u64()
            .context("expected unsigned limit")?;
        ensure!(raw % unit == 0);
        defaults["HostConfig"][name] = json!(raw);
        Ok(if raw == 0 {
            None
        } else {
            Some((raw / unit).try_into()?)
        })
    };
    let requested = api::jobs::RequestedLimits {
        memory_mib: limit("Memory", 1 << 20)?,
        cpu_millis: limit("NanoCpus", 1_000_000)?,
        pids: limit("PidsLimit", 1)?,
    };
    let effective = requested
        .resolve(Default::default())
        .context("outside standalone limits")?;
    ensure!(terminal.is_none() || effective.is_host());
    if v["HostConfig"]["NetworkMode"] == "none" {
        defaults["HostConfig"]["NetworkMode"] = json!("none");
        defaults["NetworkingConfig"] = json!({"EndpointsConfig":{}});
    }
    let mut resources = run_resources(&v, &mut defaults)?;
    resources.detached = attached == false;
    if let Some(init) = v["HostConfig"].get("Init") {
        resources.init = init.as_bool().context("expected boolean init")?;
        defaults["HostConfig"]["Init"] = json!(resources.init);
    }
    let policy = &v["HostConfig"]["RestartPolicy"];
    resources.restart = [
        Restart::No,
        Restart::OnFailure(1),
        Restart::OnFailure(2),
        Restart::UnlessStopped,
    ]
    .into_iter()
    .find(|rule| restart_policy(*rule) == *policy)
    .context("unsupported restart policy")?;
    ensure!(resources.detached || resources.restart == Restart::No);
    defaults["HostConfig"]["RestartPolicy"] = policy.clone();
    ensure!(v == defaults && (terminal.is_none() || resources == Resources::default()));
    Ok(Request::Create {
        peer,
        requested,
        image,
        name,
        argv,
        terminal,
        resources,
    })
}

fn call(req: Request) -> Result<Value> {
    exchange(req).map(|(v, _)| v)
}
fn exchange(req: Request) -> Result<(Value, UnixStream)> {
    let mut s = UnixStream::connect(api::jobs::SOCKET)?;
    api::authenticate(&s)?;
    api::send(&mut s, &req, api::jobs::MAX)?;
    let result = api::receive(
        &mut s,
        api::jobs::REPLY,
        Instant::now() + Duration::from_secs(8),
    )?;
    Ok((result, s))
}
fn dimensions(value: &Value) -> Result<[u16; 2]> {
    let size: [u16; 2] = serde_json::from_value(value.clone())?;
    ensure!(size.iter().all(|n| (1..=4096).contains(n)));
    Ok(size)
}
fn resize(s: &mut UnixStream, id: &str, args: &BTreeMap<String, String>) -> Result<()> {
    let (Some(h), Some(w)) = (args.get("h"), args.get("w")) else {
        return reply(s, 400, Value::Null);
    };
    let (Ok(rows), Ok(cols)) = (h.parse::<u16>(), w.parse::<u16>()) else {
        return reply(s, 400, Value::Null);
    };
    if args.len() != 2 || dimensions(&json!([rows, cols])).is_err() {
        return reply(s, 400, Value::Null);
    }
    let r = call(Request::Resize {
        id: id.to_owned(),
        size: [rows, cols],
    })?;
    reply(s, status(&r), Value::Null)
}
fn interactive(s: &mut UnixStream, request: Request, committed: &mut bool) -> Result<()> {
    use std::os::fd::AsRawFd;
    let (r, mut peer) = exchange(request)?;
    if status(&r) != 101 {
        return reply(s, status(&r), Value::Null);
    }
    *committed = true;
    s.write_all(b"HTTP/1.1 101 UPGRADED\r\nConnection: Upgrade\r\nUpgrade: tcp\r\nContent-Type: application/vnd.docker.raw-stream\r\n\r\n")?;
    s.set_read_timeout(Some(Duration::from_secs(2)))?;
    peer.set_read_timeout(Some(Duration::from_secs(2)))?;
    let mut buf = [0u8; 4096];
    let end = Instant::now() + Duration::from_secs(75);
    while Instant::now() < end {
        let mut fds = [s.as_raw_fd(), peer.as_raw_fd()].map(|fd| libc::pollfd {
            fd,
            events: libc::POLLIN,
            revents: 0,
        });
        // The sockets are owned for the complete poll and bounded reads.
        ensure!(unsafe { libc::poll(fds.as_mut_ptr(), 2, 250) } >= 0);
        if fds[1].revents != 0 {
            let n = peer.read(&mut buf)?;
            if n == 0 {
                break;
            }
            s.write_all(&buf[..n])?;
        }
        if fds[0].revents != 0 {
            let n = s.read(&mut buf)?;
            if n == 0 {
                break;
            }
            peer.write_all(&buf[..n])?;
        }
    }
    Ok(())
}

fn member(target: &str, action: Action) -> Result<Value> {
    call(Request::Member {
        target: target.into(),
        action,
    })
}
fn reply(s: &mut UnixStream, status: u16, data: Value) -> Result<()> {
    let (msg, reason) = match status {
        200 => ("OK", ""),
        201 => ("Created", ""),
        204 => ("No Content", ""),
        304 => ("Not Modified", ""),
        400 => ("Bad Request", "unsupported options or malformed request"),
        403 => ("Forbidden", "outside standalone grant"),
        404 => ("Not Found", "unknown image, object or route"),
        409 => ("Conflict", "name, capacity or state conflict"),
        _ => (
            "Service Unavailable",
            "unconfirmed operation, inspect state before retrying",
        ),
    };
    let body = if matches!(status, 204 | 304) || (status == 200 && data.is_null()) {
        String::new()
    } else if status >= 400 {
        json!({"message":reason}).to_string()
    } else if data == "OK" {
        "OK".into()
    } else {
        data.to_string() + "\n"
    };
    let length = if matches!(status, 204 | 304) {
        String::new()
    } else {
        format!("Content-Length: {}\r\n", body.len())
    };
    write!(s,"HTTP/1.1 {status} {msg}\r\nApi-Version: 1.56\r\nOstype: linux\r\nContent-Type: application/json\r\n{length}Connection: close\r\n\r\n{body}")?;
    Ok(())
}
fn status(v: &Value) -> u16 {
    v["status"].as_u64().unwrap_or(503) as u16
}

fn poll(id: &str, action: Action, ready: impl Fn(&Value) -> bool) -> Result<Value> {
    let until = Instant::now() + Duration::from_secs(75);
    while Instant::now() < until {
        let v = member(id, action)?;
        ensure!(status(&v) == 200);
        if ready(&v) {
            return Ok(v);
        }
        std::thread::sleep(Duration::from_millis(100));
    }
    anyhow::bail!("job timeout")
}

// Waiting for an already running service has no batch deadline. Keep
// worker capacity for stop and release disconnected client slots promptly.
fn wait_for_exit(s: &mut UnixStream, id: &str, committed: &mut bool) -> Result<()> {
    use std::sync::atomic::{AtomicUsize, Ordering};
    static WAITERS: AtomicUsize = AtomicUsize::new(0);
    struct Slot;
    impl Drop for Slot {
        fn drop(&mut self) {
            WAITERS.fetch_sub(1, Ordering::Release);
        }
    }
    if WAITERS
        .try_update(Ordering::Acquire, Ordering::Relaxed, |n| {
            (n < 4).then_some(n + 1)
        })
        .is_err()
    {
        return reply(s, 503, Value::Null);
    }
    let _slot = Slot;
    *committed = true;
    s.write_all(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nConnection: close\r\n\r\n")?;
    let deadline = Instant::now() + Duration::from_secs(75);
    s.set_read_timeout(Some(Duration::from_millis(200)))?;
    loop {
        let v = member(id, Action::Inspect)?;
        ensure!(status(&v) == 200);
        if v["clean"] == true && v["code"].is_i64() {
            writeln!(s, "{}", json!({"StatusCode":v["code"]}))?;
            return Ok(());
        }
        ensure!(
            Instant::now() < deadline
                || (v["resources"]["detached"] == true && v["state"] != "created"),
            "wait timeout"
        );
        // This endpoint accepts exactly one request per connection.
        match s.read(&mut [0u8; 1]) {
            Ok(_) => return Ok(()),
            Err(e)
                if matches!(
                    e.kind(),
                    std::io::ErrorKind::WouldBlock
                        | std::io::ErrorKind::TimedOut
                        | std::io::ErrorKind::Interrupted
                ) => {}
            Err(e) => return Err(e.into()),
        }
    }
}

fn frame(s: &mut impl Write, kind: u8, bytes: &[u8]) -> Result<()> {
    ensure!(bytes.len() <= api::jobs::STREAM);
    if !bytes.is_empty() {
        s.write_all(&[kind, 0, 0, 0])?;
        s.write_all(&(bytes.len() as u32).to_be_bytes())?;
        s.write_all(bytes)?;
    }
    Ok(())
}

// Docker puts both tags and platform digests in the tag parameter.
// Reject selector smuggling before passing the reference to native policy.
fn pull_reference(repo: &str, selector: &str) -> Option<String> {
    if repo.is_empty() || repo.contains(['@', ':']) || repo.starts_with("localhost/") {
        return None;
    }
    if let Some(pin) = selector.strip_prefix("sha256:") {
        if pin.len() == 64
            && pin
                .bytes()
                .all(|b| b.is_ascii_hexdigit() && !b.is_ascii_uppercase())
        {
            return Some(format!("{repo}@{selector}"));
        }
    } else if (1..=128).contains(&selector.len())
        && selector
            .bytes()
            .enumerate()
            .all(|(i, b)| b.is_ascii_alphanumeric() || b == b'_' || (i > 0 && b".-".contains(&b)))
    {
        return Some(format!("{repo}:{selector}"));
    }
    None
}

fn pull(s: &mut UnixStream, image: String, peer: u32) -> Result<()> {
    let until = Instant::now() + Duration::from_secs(100);
    let mut poll = None;
    loop {
        let r = call(Request::Pull {
            peer,
            image: image.clone(),
            poll,
        })?;
        match status(&r) {
            200 => {
                return reply(
                    s,
                    200,
                    json!({"status":format!("Digest: {}",r["digest"].as_str().context("digest")?)}),
                )
            }
            202 if Instant::now() < until => {
                poll = Some(r["poll"].as_str().context("ticket")?.to_owned());
                std::thread::sleep(Duration::from_millis(200));
            }
            code => return reply(s, if code == 202 { 503 } else { code }, Value::Null),
        }
    }
}

fn exec_body(body: &[u8], start: bool) -> Result<[u16; 2]> {
    let v: Value = serde_json::from_slice(body)?;
    ensure!(unique(body, &v));
    let size = dimensions(&v["ConsoleSize"])?;
    let expected = if start {
        json!({"Detach":false,"Tty":true,"ConsoleSize":size})
    } else {
        json!({"User":"","Privileged":false,"Tty":true,"ConsoleSize":size,"AttachStdin":true,"AttachStderr":true,"AttachStdout":true,"DetachKeys":"","Env":null,"WorkingDir":"","Cmd":["sh"]})
    };
    ensure!(v == expected);
    Ok(size)
}

fn ports(v: &Value) -> Value {
    let mut rows = vec![];
    if v["state"] == "running" {
        for p in v["resources"]["ports"].as_array().into_iter().flatten() {
            rows.push(json!({"IP":"127.0.0.1","PrivatePort":p["target"],"PublicPort":p["host"],"Type":"tcp"}));
        }
    }
    json!(rows)
}
fn inspect(v: &Value) -> Value {
    let r = &v["resources"];
    let limits: api::jobs::Limits = serde_json::from_value(r["limits"].clone()).unwrap_or_default();
    let mounts=r["volumes"].as_array().into_iter().flatten().map(|m|
        json!({"Type":"volume","Name":m["name"],"Destination":m["target"],"Driver":"local","RW":m["readonly"]==false})).collect::<Vec<_>>();
    let ports: Vec<api::jobs::Port> =
        serde_json::from_value(r["ports"].clone()).unwrap_or_default();
    let requested = !ports.is_empty();
    let (published, exposed) = bindings(&ports);
    let restart = serde_json::from_value(r["restart"].clone()).unwrap_or_default();
    json!({"Id":v["id"],"Created":v["created"].as_u64().map(|t|resources::timestamp(t.saturating_mul(1000000000))),"Name":format!("/{}",v["name"].as_str().unwrap_or_default()),
        "RestartCount":v["restarts"].as_u64().unwrap_or_default(),
        "Mounts":mounts,
        "NetworkSettings":{"Ports":if v["state"]=="running" {published.clone()} else {json!({})}},
        "Config":{"Env":r["env"],"ExposedPorts":exposed,"Image":v["image"],"Cmd":v["argv"],"Tty":v["tty"],"User":"65532:65532"},
        "HostConfig":{"Init":r["init"],"RestartPolicy":restart_policy(restart),"ReadonlyRootfs":true,"NetworkMode":if requested {"private"}else{"none"},"PortBindings":published,"Memory":u64::from(limits.memory_mib)<<20,"PidsLimit":limits.pids,"NanoCpus":u64::from(limits.cpu_millis)*1_000_000},
        "State":{"Status":v["state"],"Restarting":v["state"]=="restarting","Error":if v["blocked"]==true {"automatic recovery blocked"}else{""},"Running":v["state"]=="running","ExitCode":v["code"]}})
}

fn image_request(
    method: &str,
    path: &str,
    args: &BTreeMap<String, String>,
) -> Option<api::jobs::ImageAction> {
    use api::jobs::ImageAction::*;
    match (method, path) {
        ("GET", "json")
            if args
                .iter()
                .all(|(k, v)| matches!(k.as_str(), "all" | "manifests") && v == "1") =>
        {
            Some(List)
        }
        ("POST", "prune")
            if args.len() == 1
                && args.get("filters")?.as_str() == r#"{"dangling":{"true":true}}"# =>
        {
            Some(Prune)
        }
        ("GET", p) if args.is_empty() => Some(Inspect {
            source: p.strip_suffix("/json")?.into(),
        }),
        ("POST", p) if args.len() == 2 => {
            let source = p.strip_suffix("/tag")?.into();
            let repo = args.get("repo")?;
            let tag = args.get("tag")?;
            if repo.contains([':', '@']) || tag.contains([':', '@', '/']) {
                return None;
            }
            Some(Tag {
                source,
                target: format!("{repo}:{tag}"),
            })
        }
        ("DELETE", source) if args.is_empty() => Some(Remove {
            source: source.into(),
        }),
        _ => None,
    }
}

fn dispatch(s: &mut UnixStream, h: Http, committed: &mut bool, peer: u32) -> Result<()> {
    let reject = |s: &mut UnixStream, code| reply(s, code, Value::Null);
    let method = h.method.as_str();
    let args = h.args;
    if h.path == "/_ping" && args.is_empty() && matches!(method, "HEAD" | "GET") {
        return reply(
            s,
            200,
            if method == "HEAD" {
                Value::Null
            } else {
                json!("OK")
            },
        );
    }
    if matches!(h.path.as_str(), "/version" | "/v1.56/version")
        && method == "GET"
        && args.is_empty()
    {
        return reply(
            s,
            200,
            json!({"Version":env!("CARGO_PKG_VERSION"),"ApiVersion":VERSION,"MinAPIVersion":VERSION,"Os":"linux","Arch":"amd64","Platform":{"Name":"Skifflet standalone preview"}}),
        );
    }
    let Some(path) = h.path.strip_prefix("/v1.56/") else {
        return reject(s, 404);
    };
    if method == "POST" && path == "images/create" {
        let (Some(repo), Some(selector)) = (args.get("fromImage"), args.get("tag")) else {
            return reject(s, 400);
        };
        let Some(reference) = pull_reference(repo, selector).filter(|_| args.len() == 2) else {
            return reject(s, 400);
        };
        return pull(s, reference, peer);
    }
    if let Some(tail) = path.strip_prefix("images/") {
        let Some(action) = image_request(method, tail, &args) else {
            return reject(s, 400);
        };
        let mut result = call(Request::Images(action))?;
        return reply(s, status(&result), result["data"].take());
    }
    if method == "POST" && path == "containers/create" {
        if args.keys().any(|k| k != "name") {
            return reject(s, 400);
        }
        let Ok(req) = create(&h.body, args.get("name").cloned(), peer) else {
            return reject(s, 400);
        };
        let r = call(req)?;
        return reply(s, status(&r), json!({"Id":r["id"],"Warnings":[]}));
    }
    if let Some((id, op)) = path.strip_prefix("exec/").and_then(|x| x.split_once('/')) {
        if id.len() != 64 || !id.bytes().all(|b| b.is_ascii_hexdigit()) {
            return reject(s, 400);
        }
        return match (method, op) {
            ("POST", "start") if h.upgrade && args.is_empty() => {
                let Ok(size) = exec_body(&h.body, true) else {
                    return reject(s, 400);
                };
                interactive(
                    s,
                    Request::ExecStart {
                        id: id.into(),
                        size,
                    },
                    committed,
                )
            }
            ("GET", "json") if args.is_empty() => {
                let r = call(Request::ExecInspect { id: id.into() })?;
                reply(s, status(&r), r)
            }
            ("POST", "resize") => resize(s, id, &args),
            _ => reject(s, 400),
        };
    }
    let Some(key) = path.strip_prefix("containers/") else {
        return reject(s, 404);
    };
    if method == "GET" && key == "json" {
        if !(args.is_empty()
            || (args.len() == 1 && args.get("all").is_some_and(|v| v == "1" || v == "true")))
        {
            return reject(s, 400);
        }
        let list = call(Request::List)?;
        let items=list["rows"].as_array().context("inventory")?.iter().filter(|r| !args.is_empty() || r["state"]=="running" || r["state"]=="restarting").map(|v|{
            json!({"Id":v["id"],"Created":v["created"],"Ports":ports(v),"Names":[inspect(v)["Name"].clone()],"Image":v["image"],"State":v["state"],"Status":v["state"],"Command":v["argv"].as_array().map(|a|a.iter().filter_map(Value::as_str).collect::<Vec<_>>().join(" "))})
        }).collect::<Vec<_>>();
        return reply(s, 200, json!(items));
    }
    let (target, op) = key.split_once('/').unwrap_or((key, ""));
    if !api::control::valid_target(target) {
        return reject(s, 400);
    }
    match (method, op) {
        ("DELETE", "") if args.is_empty() => {
            let r = member(target, Action::Remove)?;
            reply(s, status(&r), Value::Null)
        }
        ("POST", "exec") if args.is_empty() => {
            if exec_body(&h.body, false).is_err() {
                return reject(s, 400);
            }
            let r = member(target, Action::Inspect)?;
            if status(&r) != 200 {
                return reject(s, status(&r));
            }
            let result = call(Request::ExecCreate {
                target: r["id"].as_str().context("container")?.into(),
            })?;
            reply(s, status(&result), json!({"Id":result["id"]}))
        }
        ("POST", "resize") => resize(s, target, &args),
        ("POST", "stop") if args.is_empty() => {
            let r = member(target, Action::Stop)?;
            if status(&r) != 202 {
                return reject(s, status(&r));
            }
            poll(r["id"].as_str().context("id")?, Action::Inspect, |v| {
                v["state"] == "exited" && v["clean"] == true
            })?;
            reject(s, 204)
        }
        ("POST", "start") if args.is_empty() => {
            let r = member(target, Action::Start)?;
            if status(&r) != 202 {
                return reject(s, status(&r));
            }
            poll(r["id"].as_str().context("id")?, Action::Inspect, |v| {
                matches!(
                    v["state"].as_str(),
                    Some("running" | "restarting" | "exited")
                )
            })?;
            reject(s, 204)
        }
        ("GET", "json") if args.is_empty() => {
            let r = member(target, Action::Inspect)?;
            reply(s, status(&r), inspect(&r))
        }
        ("POST", "attach" | "wait") => {
            let attach = op == "attach";
            let valid = if attach {
                h.upgrade
                    && (args.len() == 3
                        || (args.len() == 4 && args.get("stdin").is_some_and(|v| v == "1")))
                    && ["stderr", "stdout", "stream"]
                        .iter()
                        .all(|k| args.get(*k).is_some_and(|v| v == "1"))
            } else {
                args.is_empty()
                    || (args.len() == 1
                        && args
                            .get("condition")
                            .is_some_and(|v| matches!(v.as_str(), "next-exit" | "not-running")))
            };
            if !valid {
                return reject(s, 400);
            }
            let r = member(target, Action::Inspect)?;
            if status(&r) != 200 {
                return reject(s, status(&r));
            }
            let id = r["id"].as_str().context("id")?;
            if attach && r["tty"] == true {
                if args.get("stdin").is_none_or(|v| v != "1") {
                    return reject(s, 400);
                }
                return interactive(s, Request::Attach { id: id.into() }, committed);
            }
            if attach && args.contains_key("stdin") {
                return reject(s, 400);
            }
            if !attach {
                return wait_for_exit(s, id, committed);
            }
            *committed = true;
            {
                s.write_all(b"HTTP/1.1 101 UPGRADED\r\nConnection: Upgrade\r\nUpgrade: tcp\r\nContent-Type: application/vnd.docker.multiplexed-stream\r\n\r\n")?;
                let mut result = poll(id, Action::Output, |v| v["stdout"].is_array())?;
                for (kind, field) in [(1, "stdout"), (2, "stderr")] {
                    let bytes: Vec<u8> = serde_json::from_value(result[field].take())?;
                    frame(s, kind, &bytes)?;
                }
            }
            Ok(())
        }
        _ => reject(s, 400),
    }
}

pub(super) fn serve(mut s: UnixStream, peer: u32) -> Result<()> {
    s.set_write_timeout(Some(Duration::from_secs(2)))?;
    let Ok(h) = receive(&mut s) else {
        return reply(&mut s, 400, Value::Null);
    };
    let mut committed = false;
    match dispatch(&mut s, h, &mut committed, peer) {
        Err(_) if !committed => reply(&mut s, 503, Value::Null),
        outcome => outcome,
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn exec_is_an_explicit_closed_profile() -> Result<()> {
        let mut v = json!({"User":"","Privileged":false,"Tty":true,"ConsoleSize":[24,80],"AttachStdin":true,"AttachStderr":true,"AttachStdout":true,"DetachKeys":"","Env":null,"WorkingDir":"","Cmd":["sh"]});
        let parse = |v: &Value, start| exec_body(v.to_string().as_bytes(), start);
        assert_eq!(parse(&v, false)?, [24, 80]);
        for (k, value) in [
            ("User", json!("0")),
            ("Privileged", json!(true)),
            ("Env", json!(["A=B"])),
            ("Cmd", json!(["sh", "-c", "true"])),
            ("AttachStdin", json!(false)),
            ("WorkingDir", json!("/tmp")),
            ("extra", json!(null)),
        ] {
            let mut bad = v.clone();
            bad[k] = value;
            assert!(parse(&bad, false).is_err());
        }
        v = json!({"Detach":false,"Tty":true,"ConsoleSize":[30,90]});
        assert_eq!(parse(&v, true)?, [30, 90]);
        v["Detach"] = json!(true);
        assert!(parse(&v, true).is_err());
        assert!(exec_body(
            br#"{"Detach":false,"Tty":false,"Tty":true,"ConsoleSize":[30,90]}"#,
            true
        )
        .is_err());
        Ok(())
    }
    #[test]
    fn terminal_create_requires_matching_flags() -> Result<()> {
        let mut v: Value = serde_json::from_str(include_str!("create-defaults.json"))?;
        v["Image"] = json!("alpine:3.22");
        v["Cmd"] = json!(["sh"]);
        for k in [
            "AttachStdin",
            "AttachStdout",
            "AttachStderr",
            "StdinOnce",
            "OpenStdin",
            "Tty",
        ] {
            v[k] = json!(true);
        }
        v["HostConfig"]["ConsoleSize"] = json!([24, 80]);
        let parse = |value: &Value| create(value.to_string().as_bytes(), None, 42);
        assert!(matches!(
            parse(&v)?,
            Request::Create {
                terminal: Some([24, 80]),
                ..
            }
        ));
        for key in [
            "AttachStdin",
            "AttachStdout",
            "AttachStderr",
            "StdinOnce",
            "OpenStdin",
            "Tty",
        ] {
            let mut bad = v.clone();
            bad[key] = json!(false);
            assert!(parse(&bad).is_err());
        }
        for size in [
            json!([0, 80]),
            json!([24, 4097]),
            json!([24]),
            json!([1, 1, 1]),
        ] {
            v["HostConfig"]["ConsoleSize"] = size;
            assert!(parse(&v).is_err());
        }
        Ok(())
    }
    #[test]
    fn pull_selectors_stay_separate() {
        let pin = format!("sha256:{}", "a".repeat(64));
        assert_eq!(
            pull_reference("example/app", "Rc-1.2").as_deref(),
            Some("example/app:Rc-1.2")
        );
        assert_eq!(
            pull_reference("alpine", &pin),
            Some(format!("alpine@{pin}"))
        );
        for (r, t) in [
            ("x", ""),
            ("x", "sha256:abc"),
            ("x", "-bad"),
            ("x", "v@sha256:bad"),
            ("x:y", "v"),
            ("localhost/x", "v"),
            ("x", "../y"),
        ] {
            assert!(pull_reference(r, t).is_none());
        }
    }
    #[test]
    fn preserve_bytes_and_channels() -> Result<()> {
        let mut out = vec![];
        frame(&mut out, 1, &[0, 255])?;
        frame(&mut out, 1, &[])?;
        frame(&mut out, 2, b"x")?;
        assert_eq!(
            out,
            [1, 0, 0, 0, 0, 0, 0, 2, 0, 255, 2, 0, 0, 0, 0, 0, 0, 1, b'x']
        );
        assert!(frame(&mut out, 1, &[0; api::jobs::STREAM + 1]).is_err());
        Ok(())
    }
    #[test]
    fn named_run_profile() -> Result<()> {
        let mut v: Value = serde_json::from_str(include_str!("create-defaults.json"))?;
        v["Image"] = json!("busybox");
        v["Cmd"] = json!(["true"]);
        v["AttachStdout"] = json!(false);
        v["AttachStderr"] = json!(false);
        v["Env"] = json!(["MESSAGE=a=b"]);
        v["HostConfig"]["Binds"] = json!(["demo-data:/data:ro"]);
        v["HostConfig"]["PortBindings"] =
            json!({"8080/tcp":[{"HostIp":"127.0.0.1","HostPort":"18080"}]});
        v["ExposedPorts"] = json!({"8080/tcp":{}});
        let parse = |x: &Value| create(x.to_string().as_bytes(), None, 42);
        let Request::Create { resources: r, .. } = parse(&v)? else {
            panic!()
        };
        assert_eq!(r.env, ["MESSAGE=a=b"]);
        assert!(r.ports.len() == 1 && r.volumes[0].readonly);
        let mut state = json!({"state":"created","resources":r});
        assert_eq!(inspect(&state)["Mounts"][0]["RW"], false);
        assert_eq!(inspect(&state)["NetworkSettings"]["Ports"], json!({}));
        state["state"] = json!("running");
        assert_eq!(
            inspect(&state)["NetworkSettings"]["Ports"],
            v["HostConfig"]["PortBindings"]
        );
        for (path, bad) in [
            ("/HostConfig/Binds", json!(["/tmp:/data"])),
            ("/HostConfig/Binds", json!(["vol:/data", "other:/data"])),
            ("/HostConfig/Binds", json!(["vol:/data:z"])),
            ("/HostConfig/Binds", json!(["vol:/etc"])),
            ("/HostConfig/NetworkMode", json!("none")),
            ("/HostConfig/PortBindings", json!({"8080/udp":[]})),
            (
                "/HostConfig/PortBindings/8080~1tcp/0/HostIp",
                json!("0.0.0.0"),
            ),
            ("/ExposedPorts", json!({})),
            ("/Env", json!(["MESSAGE"])),
            ("/Env", json!(["MESSAGE=a", "MESSAGE=b"])),
            ("/Env", json!(["PATH=/"])),
        ] {
            let mut changed = v.clone();
            *changed.pointer_mut(path).unwrap() = bad;
            assert!(parse(&changed).is_err(), "{path}");
        }
        Ok(())
    }
    #[test]
    fn two_mappings_round_trip_and_collisions_fail_closed() -> Result<()> {
        let mut v: Value = serde_json::from_str(include_str!("create-defaults.json"))?;
        v["Image"] = json!("busybox");
        v["Cmd"] = json!(["httpd", "-f"]);
        v["AttachStdout"] = json!(false);
        v["AttachStderr"] = json!(false);
        v["Env"] = json!(["MESSAGE=one", "ASSET=two"]);
        v["HostConfig"]["Binds"] = json!(["demo-assets:/assets:ro", "demo-data:/data:rw"]);
        v["HostConfig"]["PortBindings"] = json!({"8080/tcp":[{"HostIp":"127.0.0.1","HostPort":"18081"}],"8081/tcp":[{"HostIp":"127.0.0.1","HostPort":"18080"}]});
        v["ExposedPorts"] = json!({"8080/tcp":{},"8081/tcp":{}});
        let parse = |x: &Value| create(x.to_string().as_bytes(), None, 42);
        let Request::Create { resources: r, .. } = parse(&v)? else {
            panic!()
        };
        assert!(r.detached && r.volumes[0].readonly && !r.volumes[1].readonly);
        let state = json!({"state":"running","resources":r});
        assert_eq!(
            inspect(&state)["NetworkSettings"]["Ports"],
            v["HostConfig"]["PortBindings"]
        );
        assert_eq!(ports(&state).as_array().unwrap().len(), 2);
        for (path, bad) in [
            (
                "/HostConfig/PortBindings/8081~1tcp/0/HostPort",
                json!("18081"),
            ),
            (
                "/HostConfig/PortBindings/8080~1tcp/0/HostPort",
                json!("018080"),
            ),
            (
                "/HostConfig/PortBindings/8080~1tcp",
                json!([{"HostIp":"127.0.0.1","HostPort":"18081"},{}]),
            ),
            ("/HostConfig/Binds/1", json!("demo-assets:/data")),
            ("/HostConfig/Binds/1", json!("demo-data:/assets")),
            ("/HostConfig/Binds/1", json!("demo-data:/data:ro,z")),
        ] {
            let mut bad_request = v.clone();
            *bad_request.pointer_mut(path).unwrap() = bad;
            assert!(parse(&bad_request).is_err(), "{path}");
        }
        Ok(())
    }
    #[test]
    fn restart_and_init_contract() -> Result<()> {
        let mut v: Value = serde_json::from_str(include_str!("create-defaults.json"))?;
        v["Image"] = json!("busybox");
        v["Cmd"] = json!(["true"]);
        v["AttachStdout"] = json!(false);
        v["AttachStderr"] = json!(false);
        v["HostConfig"]["Init"] = json!(true);
        let parse = |x: &Value| create(x.to_string().as_bytes(), None, 42);
        for rule in [
            Restart::No,
            Restart::OnFailure(1),
            Restart::OnFailure(2),
            Restart::UnlessStopped,
        ] {
            v["HostConfig"]["RestartPolicy"] = restart_policy(rule);
            let Request::Create { resources: r, .. } = parse(&v)? else {
                panic!()
            };
            assert!(r.init && r.restart == rule);
            let info = inspect(&json!({"resources":r,"state":"restarting","restarts":1}));
            assert_eq!(info["RestartCount"], 1);
            assert_eq!(info["State"]["Restarting"], true);
            assert_eq!(info["HostConfig"]["RestartPolicy"], restart_policy(rule));
            assert_eq!(info["HostConfig"]["Init"], true);
        }
        for bad in [
            restart_policy(Restart::OnFailure(0)),
            restart_policy(Restart::OnFailure(3)),
            json!({"Name":"always","MaximumRetryCount":0}),
            json!({"Name":"unless-stopped","MaximumRetryCount":1}),
        ] {
            v["HostConfig"]["RestartPolicy"] = bad;
            assert!(parse(&v).is_err());
        }
        v["HostConfig"]["RestartPolicy"] = restart_policy(Restart::UnlessStopped);
        v["AttachStdout"] = json!(true);
        v["AttachStderr"] = json!(true);
        assert!(parse(&v).is_err());
        v["HostConfig"]["RestartPolicy"] = restart_policy(Restart::No);
        v["HostConfig"]["Init"] = json!("yes");
        assert!(parse(&v).is_err());
        Ok(())
    }
    #[test]
    fn client_defaults_are_closed() -> Result<()> {
        let mut config: Value = serde_json::from_str(include_str!("create-defaults.json"))?;
        config["Image"] = json!("busybox");
        config["Cmd"] = json!(["true"]);
        config["AttachStdout"] = json!(true);
        config["AttachStderr"] = json!(true);
        assert!(create(&serde_json::to_vec(&config)?, None, 42).is_ok());
        for field in [
            "Privileged",
            "Binds",
            "NetworkMode",
            "Memory",
            "CapAdd",
            "Devices",
            "Unrecognized",
        ] {
            let mut changed = config.clone();
            changed["HostConfig"][field] = json!(true);
            assert!(create(&serde_json::to_vec(&changed)?, None, 42).is_err());
        }
        let raw = br#"{"a":{"b":1,"\u0062":2}}"#;
        assert!(!unique(raw, &serde_json::from_slice(raw)?));
        Ok(())
    }
    #[test]
    fn deny_credentials_or_ambiguous_framing() -> Result<()> {
        for header in [
            "Authorization: test",
            "X-Registry-Auth: other",
            "Content-Length: 0\r\nContent-Length: 0",
            "Transfer-Encoding: chunked",
        ] {
            let (mut a, mut b) = UnixStream::pair()?;
            write!(
                a,
                "POST /v1.56/images/create HTTP/1.1\r\nHost: d\r\n{header}\r\n\r\n"
            )?;
            assert!(receive(&mut b).is_err());
        }
        Ok(())
    }

    #[test]
    fn limits_preserve_units_and_omissions() -> Result<()> {
        let mut v: Value = serde_json::from_str(include_str!("create-defaults.json"))?;
        v["Image"] = json!("alpine");
        v["Cmd"] = json!(["id"]);
        v["AttachStdout"] = json!(true);
        v["AttachStderr"] = json!(true);
        v["HostConfig"]["Memory"] = json!(32 << 20);
        v["HostConfig"]["NanoCpus"] = json!(250_000_000);
        let parse = |x: &Value| create(x.to_string().as_bytes(), None, 42);
        let Request::Create {
            requested,
            mut resources,
            ..
        } = parse(&v)?
        else {
            unreachable!()
        };
        assert_eq!(requested.pids, None);
        resources.limits = requested
            .resolve(api::jobs::Limits {
                pids: 12,
                ..Default::default()
            })
            .unwrap();
        let info = inspect(&json!({"resources":resources}));
        assert_eq!(info["HostConfig"]["Memory"], 32 << 20);
        assert_eq!(info["HostConfig"]["NanoCpus"], 250_000_000);
        assert_eq!(info["HostConfig"]["PidsLimit"], 12);
        for (name, bad) in [
            ("Memory", 33_554_433_i64),
            ("Memory", 65 << 20),
            ("NanoCpus", 250_000_001),
            ("PidsLimit", -1),
            ("PidsLimit", 33),
            ("PidsLimit", 65552),
        ] {
            let mut x = v.clone();
            x["HostConfig"][name] = json!(bad);
            assert!(parse(&x).is_err());
        }
        Ok(())
    }
}

#[cfg(test)]
mod image_tests {
    use super::*;
    #[test]
    fn closed_image_routes() {
        use api::jobs::ImageAction::*;
        let parse = |method, path, q| image_request(method, path, &list::query_args(q).unwrap());
        assert!(matches!(parse("GET", "json", "manifests=1"), Some(List)));
        assert!(
            matches!(parse("GET","library/alpine:a/json",""),Some(Inspect{source}) if source=="library/alpine:a")
        );
        assert!(
            matches!(parse("POST","alpine:a/tag","repo=docker.io%2Flibrary%2Falpine&tag=b"),Some(Tag{target,..}) if target=="docker.io/library/alpine:b")
        );
        assert!(matches!(
            parse("DELETE", "alpine:a", ""),
            Some(Remove { .. })
        ));
        assert!(matches!(
            parse(
                "POST",
                "prune",
                "filters=%7B%22dangling%22%3A%7B%22true%22%3Atrue%7D%7D"
            ),
            Some(Prune)
        ));
        for (m, p, q) in [
            ("DELETE", "alpine:a", "force=1"),
            ("POST", "prune", ""),
            (
                "POST",
                "prune",
                "filters=%7B%22dangling%22%3A%7B%22false%22%3Atrue%7D%7D",
            ),
            ("POST", "alpine/tag", "repo=alpine&tag=x&extra=1"),
            ("GET", "json", "filters=x"),
        ] {
            assert!(parse(m, p, q).is_none());
        }
    }
}
