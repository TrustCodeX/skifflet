//! The lifecycle principal cannot query the reader or native operator socket.
use super::*;
use api::control::{valid_target, Action, Outcome, Request, MAX, SOCKET};

fn parse(method: &str, target: &str) -> Result<Request, u16> {
    let path = target.strip_prefix("/v1.56/containers/").ok_or(404u16)?;
    if path.contains('?') {
        return Err(400);
    }
    let (name, action) = match method {
        "POST" => match path.rsplit_once('/') {
            Some((key, "stop")) => (key, Action::Stop),
            Some((key, "start")) => (key, Action::Start),
            Some((key, "restart")) => (key, Action::Restart),
            _ => return Err(404),
        },
        "DELETE" => (path, Action::Remove),
        _ => return Err(405),
    };
    if !valid_target(name) {
        return Err(400);
    }
    Ok(Request::Apply {
        action,
        target: name.to_owned(),
    })
}

fn exchange(request: &Request, until: Instant) -> Result<Outcome> {
    let mut s = UnixStream::connect(SOCKET)?;
    api::authenticate(&s)?;
    api::send(&mut s, request, MAX)?;
    api::receive(
        &mut s,
        MAX,
        until.min(Instant::now() + Duration::from_secs(6)),
    )
}

fn wait(request: &Request) -> Result<Outcome> {
    let until = Instant::now() + Duration::from_secs(35);
    let result = exchange(request, until)?;
    let Outcome::Pending(receipt) = result else {
        return Ok(result);
    };
    let status = Request::Status { receipt };
    // A missing response never causes another Apply. Retry only receipt reads.
    while Instant::now() < until {
        std::thread::sleep(Duration::from_millis(120));
        match exchange(&status, until) {
            Ok(Outcome::Pending(_)) | Err(_) => continue,
            Ok(Outcome::Done) => return Ok(Outcome::Done),
            _ => return Ok(Outcome::Failed),
        }
    }
    Ok(Outcome::Failed)
}

pub(super) fn dispatch(method: &str, target: &str) -> Reply {
    let request = match parse(method, target) {
        Ok(req) => req,
        Err(status) => return error(status, "unsupported control request or options"),
    };
    match wait(&request) {
        Ok(Outcome::Done) => Reply(204, String::new(), Mode::Fixed),
        Ok(Outcome::Unchanged) => Reply(304, String::new(), Mode::Fixed),
        Ok(Outcome::Missing) => error(404, "no such container"),
        Ok(Outcome::Conflict) => error(
            409,
            "container state or selection conflicts with this operation",
        ),
        Ok(Outcome::Denied) => error(403, "outside lifecycle grant"),
        _ => error(
            503,
            "operation unconfirmed, inspect native state before retrying",
        ),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn only_plain_versioned_lifecycle_operations() {
        for (method, path, action) in [
            ("POST", "cache/start", Action::Start),
            ("POST", "cache/stop", Action::Stop),
            ("POST", "abc/restart", Action::Restart),
            ("DELETE", "demo-cache-1", Action::Remove),
        ] {
            let target = format!("/v1.56/containers/{path}");
            assert!(matches!(parse(method,&target),Ok(Request::Apply{action:a,..}) if a==action));
            let req = format!("{method} {target} HTTP/1.1\r\nHost: d\r\n\r\n");
            assert_eq!(handle(req.as_bytes(), UID, || panic!()).0, 405);
        }
    }
    #[test]
    fn deny_options_and_wrong_paths_before_connect() {
        for req in [
            "POST /v1.56/containers/a/restart?t=1",
            "POST /v1.56/containers/a/stop?signal=INT",
            "DELETE /v1.56/containers/cache?v=1",
            "DELETE /v1.56/containers/cache?force=1",
            "DELETE /v1.56/containers/a%2fb",
            "POST /v1.55/containers/a/start",
            "POST /containers/a/start",
            "POST /v1.56/containers/create",
            "POST /v1.56/containers/a/kill",
            "GET /v1.56/containers/json",
        ] {
            let wire = format!("{req} HTTP/1.1\r\nHost: d\r\n\r\n");
            assert!((400..500).contains(&handle(wire.as_bytes(), api::control::UID, || panic!()).0));
        }
        for h in [
            "Content-Length: 2",
            "Transfer-Encoding: chunked",
            "X-Registry-Auth: test",
        ] {
            let wire = format!("POST /v1.56/containers/a/start HTTP/1.1\r\nHost: d\r\n{h}\r\n\r\n");
            assert!((400..500).contains(&handle(wire.as_bytes(), api::control::UID, || panic!()).0));
        }
    }
}
