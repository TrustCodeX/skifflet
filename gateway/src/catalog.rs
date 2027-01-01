//! Evidence is scoped to one configured route. All clocks are nanoseconds.
use crate::{hex, Config};
use anyhow::{ensure, Result};
use serde::Deserialize;
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::collections::HashSet;
use std::time::{Instant, SystemTime, UNIX_EPOCH};

const SEC: u64 = 1_000_000_000;
const LEASE: u64 = 15 * SEC;
const FRESH: u64 = 13 * SEC;

#[derive(Clone, Copy)]
pub struct Now {
    pub wall: u64,
    pub tick: u64,
}

impl Now {
    pub fn since(origin: Instant) -> Self {
        Self {
            wall: SystemTime::now()
                .duration_since(UNIX_EPOCH)
                .unwrap_or_default()
                .as_nanos() as u64,
            tick: origin.elapsed().as_nanos() as u64,
        }
    }
}

#[derive(Deserialize, Clone, PartialEq)]
#[serde(deny_unknown_fields)]
pub struct Report {
    schema: String,
    scope: [String; 3],
    host: String,
    kind: String,
    coverage: String,
    generation: u64,
    sequence: u64,
    observed: u64,
    service: String,
    revision: String,
    instance: String,
    invocation: String,
    image: String,
    interface: String,
    binding: String,
    address: String,
    ready: Value,
}

impl Report {
    fn validate(&self, host: &str, route: &Config, now: Now) -> Result<()> {
        ensure!(
            self.schema == "skifflet.catalog.host/v1"
                && self.scope == ["skifflet", "pilot", "synthetic"]
                && self.host == host
                && self.kind == "snapshot"
                && self.coverage == "complete"
                && self.image == route.image
                && self.service == route.service
                && self.interface == route.interface
                && self.address == "127.0.0.1:18080"
        );
        #[cfg(feature = "static-lab")]
        if let Some(revision) = &route.site_revision {
            ensure!(self.revision == *revision);
        }
        ensure!(self.ready.is_boolean() || self.ready.is_null());
        ensure!(
            self.generation > 0
                && self.generation <= self.observed
                && self.sequence > 0
                && self.sequence <= i64::MAX as u64
                && self.observed <= i64::MAX as u64
                && self.observed <= now.wall + SEC
                && now.wall.saturating_sub(self.observed) < LEASE
        );
        ensure!(hex(&self.revision, 64) && hex(&self.instance, 32) && hex(&self.invocation, 32));
        let id = Sha256::digest(format!("{}-tcp-18080", self.invocation));
        ensure!(self.binding == format!("{id:x}"));
        Ok(())
    }
    fn cursor(&self) -> (u64, u64) {
        (self.generation, self.sequence)
    }
}

#[derive(Default)]
pub struct Node {
    report: Option<Report>,
    deadline: u64,
    poison: Option<(u64, u64)>,
    unavailable: bool,
    last_wall: u64,
    streak: u8,
    checked: u64,
    pub checks: u64,
    pub failed_checks: u64,
    pub requests: u64,
    pub errors: u64,
    pub down_events: u64,
    pub last_ms: u64,
}

impl Node {
    #[cfg(feature = "static-lab")]
    pub fn instance(&self) -> Option<&str> {
        self.report.as_ref().map(|r| r.instance.as_str())
    }

    fn membership(&self, now: Now) -> &'static str {
        if self.unavailable || self.poison.is_some() {
            return "unavailable";
        }
        let Some(r) = &self.report else {
            return "unknown";
        };
        if now.wall < self.last_wall || now.wall >= r.observed + LEASE || now.tick >= self.deadline
        {
            return "expired";
        }
        match r.ready.as_bool() {
            Some(true) => "ready",
            Some(false) => "unready",
            None => "unknown",
        }
    }
    pub fn candidate(&self, now: Now) -> bool {
        self.membership(now) == "ready"
    }
    pub fn available(&self, now: Now) -> bool {
        self.candidate(now) && self.streak >= 2 && now.tick < self.checked + FRESH
    }
    pub fn withdraw(&mut self) {
        if self.streak == 2 {
            self.down_events += 1;
        }
        self.streak = 0;
    }
    pub fn probe(&mut self, now: Now, ok: bool, ms: u64) {
        self.checks += 1;
        self.last_ms = ms;
        if !ok || !self.candidate(now) {
            self.failed_checks += 1;
            self.withdraw();
            return;
        }
        if now.tick >= self.checked + FRESH {
            self.withdraw();
        }
        self.checked = now.tick;
        self.streak = (self.streak + 1).min(2);
    }
    pub fn status(&self, now: Now) -> Value {
        let live = self.report.as_ref().filter(|_| self.candidate(now));
        json!({"membership":self.membership(now),"eligible":self.available(now),
            "instance":live.map(|r|&r.instance),"revision":live.map(|r|&r.revision),
            "streak":self.streak,"requests":self.requests,"errors":self.errors,
            "checks":self.checks,"failed_checks":self.failed_checks,"down_events":self.down_events,
            "last_ms":self.last_ms})
    }
}

#[derive(Default)]
pub struct Pool {
    pub nodes: [Node; 2],
    // Keys are never recycled during this process lifetime.
    instances: HashSet<String>,
    invocations: HashSet<String>,
    pub revision: u64,
    pub next: usize,
    pub retries: u64,
    pub unavailable: u64,
}

impl Pool {
    pub fn observe(&mut self, idx: usize, cfg: &Config, input: Result<Report>, now: Now) -> bool {
        if self.accept(idx, cfg, input, now).is_err() {
            self.nodes[idx].unavailable = true;
            self.nodes[idx].withdraw();
            return false;
        }
        let node = &mut self.nodes[idx];
        node.unavailable = false;
        if !node.candidate(now) {
            node.withdraw();
            return false;
        }
        true
    }

    fn accept(&mut self, idx: usize, cfg: &Config, input: Result<Report>, now: Now) -> Result<()> {
        let n = &mut self.nodes[idx];
        if !n.candidate(now) {
            n.withdraw();
        }
        let r = input?;
        r.validate(&cfg.peers[idx].host, cfg, now)?;
        ensure!(now.wall >= n.last_wall);
        n.last_wall = now.wall;
        let cursor = r.cursor();
        ensure!(n.poison.is_none_or(|c| cursor > c));
        let mut replacement = true;
        if let Some(old) = &n.report {
            if cursor < old.cursor() {
                return Ok(());
            }
            if cursor == old.cursor() && r == *old {
                return Ok(());
            }
            // A conflicting cursor remains quarantined until a newer valid report arrives.
            n.poison = Some(cursor);
            ensure!(cursor > old.cursor() && r.observed >= old.observed);
            if r.instance == old.instance {
                ensure!(
                    r.invocation == old.invocation
                        && r.revision == old.revision
                        && r.binding == old.binding
                );
                replacement = false;
            }
        }
        if replacement {
            ensure!(
                self.instances.len() < 256
                    && !self.instances.contains(&r.instance)
                    && !self.invocations.contains(&r.invocation)
            );
            self.instances.insert(r.instance.clone());
            self.invocations.insert(r.invocation.clone());
            n.withdraw();
        }
        n.deadline = now.tick + (LEASE - now.wall.saturating_sub(r.observed));
        n.report = Some(r);
        n.poison = None;
        self.revision += 1;
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn cfg() -> Config {
        serde_json::from_str(include_str!("../example.json")).unwrap()
    }
    fn now(t: u64) -> Now {
        Now {
            wall: (100 + t) * SEC,
            tick: t * SEC,
        }
    }
    fn sample(t: u64, id: u8) -> Report {
        let invocation = format!("{id:032x}");
        let binding = format!("{:x}", Sha256::digest(format!("{invocation}-tcp-18080")));
        serde_json::from_value(json!({
            "scope":["skifflet","pilot","synthetic"],"host":"A",
            "schema":"skifflet.catalog.host/v1","kind":"snapshot","coverage":"complete",
            "generation":1,"sequence":t+1,"observed":now(t).wall,
            "service":"pulse","interface":"http","image":cfg().image,
            "address":"127.0.0.1:18080","ready":true,
            "revision":"e".repeat(64),"invocation":invocation,"binding":binding,
            "instance":format!("{:032x}",id+10)
        }))
        .unwrap()
    }
    #[cfg(feature = "static-lab")]
    #[test]
    fn require_the_reviewed_site_and_live_owner() {
        let mut c = cfg();
        c.service = "web".into();
        c.route = "/site".into();
        c.image = crate::SITE_IMAGE.into();
        assert!(c.validate().is_err());
        c.site_revision = Some("e".repeat(64));
        c.validate().unwrap();
        let mut pool = Pool::default();
        let mut r = sample(0, 1);
        r.service = c.service.clone();
        r.image = c.image.clone();
        assert!(pool.observe(0, &c, Ok(r), now(0)));
        let expected = pool.nodes[0].instance();
        let check = |value: Value| {
            crate::transport::site(&serde_json::to_vec(&value).unwrap(), &c.peers[0], expected)
        };
        let data = json!({"node":"A","instance":expected,"body":"a-static"});
        check(data.clone()).unwrap();
        for (k, v) in [
            ("instance", "stale"),
            ("node", "B"),
            ("body", "other"),
            ("extra", "value"),
        ] {
            let mut bad = data.clone();
            bad[k] = json!(v);
            assert!(check(bad).is_err());
        }
        let mut changed = sample(5, 1);
        changed.image = c.image.clone();
        changed.service = c.service.clone();
        changed.revision = "d".repeat(64);
        assert!(!pool.observe(0, &c, Ok(changed), now(5)));
        c.peers[1].address = "10.0.0.1:18444".parse().unwrap();
        assert!(c.validate().is_err());
        c.peers[1].address = cfg().peers[1].address;
        c.image = cfg().image;
        assert!(c.validate().is_err());
    }

    fn admit() -> Pool {
        let mut p = Pool::default();
        for t in [0, 5] {
            assert!(p.observe(0, &cfg(), Ok(sample(t, 1)), now(t)));
            p.nodes[0].probe(now(t), true, 3);
            assert_eq!(p.nodes[0].available(now(t)), t == 5);
        }
        p
    }

    #[test]
    fn reject_invalid_route_and_targets() {
        cfg().validate().unwrap();
        for (k, v) in [
            ("listen", "0.0.0.0:8000"),
            ("route", "/status"),
            ("image", "latest"),
            ("interface", "other"),
        ] {
            let mut raw: Value = serde_json::from_str(include_str!("../example.json")).unwrap();
            raw[k] = json!(v);
            assert!(serde_json::from_value::<Config>(raw)
                .unwrap()
                .validate()
                .is_err());
        }
        let mut c = cfg();
        c.peers[1].address = c.peers[0].address;
        assert!(c.validate().is_err());
        c.peers[1].address = "8.8.8.8:8443".parse().unwrap();
        assert!(c.validate().is_err());
    }

    #[test]
    fn reject_wrong_scope_identity_and_age() {
        for field in [
            "schema",
            "host",
            "image",
            "coverage",
            "interface",
            "binding",
            "address",
            "service",
        ] {
            let mut bad = sample(0, 1);
            let key = match field {
                "schema" => &mut bad.schema,
                "host" => &mut bad.host,
                "image" => &mut bad.image,
                "coverage" => &mut bad.coverage,
                "interface" => &mut bad.interface,
                "binding" => &mut bad.binding,
                "address" => &mut bad.address,
                _ => &mut bad.service,
            };
            key.push('x');
            assert!(bad.validate("A", &cfg(), now(0)).is_err());
        }
        let mut bad = sample(0, 1);
        bad.scope[0] = "another".into();
        assert!(bad.validate("A", &cfg(), now(0)).is_err());
        assert!(sample(0, 1).validate("A", &cfg(), now(15)).is_err());
        assert!(sample(5, 1).validate("A", &cfg(), now(3)).is_err());
        assert!(serde_json::from_str::<Report>(r#"{"host":"A","host":"A"}"#).is_err());
    }

    #[test]
    fn duplicates_and_older_reports_do_not_refresh() {
        let mut p = admit();
        for t in [1, 5] {
            assert!(p.observe(0, &cfg(), Ok(sample(t, 1)), now(12)));
        }
        assert_eq!(p.revision, 2);
        let n = &p.nodes[0];
        assert!(n.available(now(12)));
        assert!(!n.available(now(18)));
        assert!(!n.candidate(now(20)));
        assert!(!n.candidate(Now {
            wall: now(12).wall,
            tick: now(20).tick
        }));
        assert!(!n.candidate(now(11)));
    }

    #[test]
    fn conflicting_cursor_requires_new_evidence() {
        let mut p = admit();
        let mut bad = sample(5, 1);
        bad.ready = json!(false);
        assert!(!p.observe(0, &cfg(), Ok(bad), now(6)));
        assert!(!p.observe(0, &cfg(), Ok(sample(5, 1)), now(7)));
        assert!(p.observe(0, &cfg(), Ok(sample(8, 1)), now(8)));
        assert!(!p.nodes[0].available(now(8)));
    }

    #[test]
    fn replaced_instances_retire_and_never_inherit_probes() {
        let mut p = admit();
        assert!(p.observe(0, &cfg(), Ok(sample(9, 2)), now(9)));
        p.nodes[0].probe(now(9), true, 1);
        assert!(!p.nodes[0].available(now(9)));
        assert!(!p.observe(0, &cfg(), Ok(sample(10, 1)), now(10)));
        let mut conflict = sample(11, 2);
        conflict.revision = "a".repeat(64);
        assert!(!p.observe(0, &cfg(), Ok(conflict), now(11)));
        let mut run = sample(12, 2);
        run.instance = "f".repeat(32);
        assert!(!p.observe(0, &cfg(), Ok(run), now(12)));
    }

    #[test]
    fn observation_failure_and_unknown_health_withdraw_immediately() {
        let mut p = admit();
        assert!(!p.observe(0, &cfg(), Err(anyhow::anyhow!("offline")), now(6)));
        assert!(!p.nodes[0].available(now(6)));
        for ready in [Value::Null, json!(false)] {
            let mut p = admit();
            let mut unknown = sample(6, 1);
            unknown.ready = ready;
            assert!(!p.observe(0, &cfg(), Ok(unknown), now(6)));
            assert!(!p.nodes[0].available(now(6)));
        }
    }
}
