//! Closed operator input. Never merge general-purpose grants into this profile.
use super::*;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct File {
    pub hosted_site: Site,
}

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Site {
    pub project: String,
    pub image: String,
}

// The unit and policy must agree. Losing a file must not select an
// ordinary deployment. Read environment variables only in the controller.
pub fn check_controller(
    hosted: bool,
    get: impl Fn(&str) -> Option<std::ffi::OsString>,
) -> Result<()> {
    use std::ffi::OsStr;
    let marker = get("SKIFFLET_HOSTED_SITE");
    if hosted || marker.is_some() {
        let one = Some(OsStr::new("1"));
        ensure!(
            hosted
                && marker.as_deref() == one
                && get("SKIFFLET_OFFLINE").as_deref() == one
                && CONFLICTS.iter().all(|key| get(key).is_none()),
            "invalid hosted site controller"
        );
    }
    Ok(())
}
const CONFLICTS: &[&str] = &[
    "SKIFFLET_JOB_IMAGE",
    "SKIFFLET_INVENTORY_PROJECT",
    "SKIFFLET_CONTROL_REVISION",
    "SKIFFLET_AUTO_PULL",
    "SKIFFLET_IMPORT_ONLY",
    "SKIFFLET_LOCAL_IMAGES",
];

impl Site {
    // Match the CLI's resolved representation, including absent argv overrides.
    // A changed model requires a separate guest and policy.
    pub fn model(&self) -> Value {
        json!({
            "name": self.project,
            "networks": {"private": {"name":format!("{}_private",self.project),
                "internal":true,"driver":"bridge","ipam":{}}},
            "services":{"web":{
                "image":self.image,"command":null,"entrypoint":null,
                "pull_policy":"never","read_only":true,
                "mem_limit":"64m","cpus":"0.5","pids_limit":32,
                "networks":{"private":null},
                "ports":[{"host_ip":"127.0.0.1","published":"18080",
                    "target":8080,"mode":"ingress","protocol":"tcp"}]
            }}
        })
    }

    pub(super) fn policy(self) -> Result<Policy> {
        let (repo, _) = self
            .image
            .split_once("@sha256:")
            .context("site requires a digest")?;
        let model = self.model();
        api::OciProject::parse(&model)?;
        let revision = digest(serde_json::to_vec(&model)?);
        let mut p: Policy = serde_json::from_value(json!({
            "repositories":[repo],"require_digest":true,
            "allow_defaults":false,"allow_commands":false,"allow_terminal":false,
            "allow_private_network":true,"allow_loopback_publish":true,
            "allow_oci_compose":true,
            "projects":{(revision):{"users":{"web":65532}}}
        }))?;
        ensure!(
            p.canonical(&self.image)? == self.image,
            "noncanonical site image"
        );
        p.site = Some(self);
        p.checked()
    }

    pub fn admits(&self, project: &Value) -> bool {
        project == &self.model()
    }

    pub fn allows(&self, op: &Operation) -> bool {
        use api::ComposeAction::*;
        match op {
            Operation::Info {} | Operation::Images {} => true,
            Operation::ImageInspect { image }
            | Operation::Pull { image }
            | Operation::Pullstatus { image, .. } => image == &self.image,
            Operation::Catalog { project } => project.as_ref() == Some(&self.project),
            Operation::Compose { action, .. } => matches!(
                action,
                Plan {} | Up { .. } | Ps {} | Logs { .. } | Down { .. }
            ),
            _ => false,
        }
    }

    // libcontainer validates PATH even for the absolute /site entrypoint.
    // Never take the search path from the image, operator or launcher.
    pub fn executor_env(&self, env: &mut Vec<String>, requested: &[String]) -> Result<()> {
        ensure!(
            env.is_empty() && requested.is_empty(),
            "unexpected site environment"
        );
        env.push("PATH=/".into());
        Ok(())
    }

    pub fn check_image(&self, cfg: &Value) -> Result<()> {
        ensure!(
            matches!(cfg["User"].as_str(), Some("65532" | "65532:65532"))
                && cfg["Entrypoint"] == json!(["/site"])
                && (cfg["Cmd"].is_null() || cfg["Cmd"] == json!([]))
                && (cfg["Env"].is_null() || cfg["Env"] == json!([]))
                && cfg["Healthcheck"].is_null()
                && cfg["Volumes"].is_null(),
            "unexpected hosted site image configuration"
        );
        Ok(())
    }
}

pub fn managed() -> bool {
    env::var("SKIFFLET_HOSTED_BOOT").is_ok_and(|v| v.starts_with("managed:"))
}

fn valid_uuid(value: &str) -> bool {
    value.len() == 36
        && value.bytes().enumerate().all(|(i, c)| match i {
            8 | 13 | 18 | 23 => c == b'-',
            _ => c.is_ascii_digit() || (b'a'..=b'f').contains(&c),
        })
        && value.bytes().any(|c| c != b'-' && c != b'0')
}

fn device_for<'a>(binding: &'a str, actual: &str) -> Result<&'a str> {
    let mut parts = binding.split(':');
    let mode = parts.next();
    let vm = parts.next().context("guest UUID required")?;
    let disk = parts.next().context("filesystem UUID required")?;
    ensure!(
        matches!(mode, Some("once" | "managed"))
            && parts.next().is_none()
            && valid_uuid(vm)
            && valid_uuid(disk)
            && vm == actual,
        "invalid hosted boot assignment"
    );
    Ok(disk)
}

// An operator assertion checked against kernel-visible identities, not remote attestation.
pub fn boot_binding() -> Result<Option<String>> {
    use std::os::unix::fs::FileTypeExt;
    let Some(raw) = env::var_os("SKIFFLET_HOSTED_BOOT") else {
        return Ok(None);
    };
    ensure!(
        (hosted().is_some() || delegation::policy().is_some()) && lan::offline() && current(),
        "hosted boot requires the closed offline profile"
    );
    let binding = raw.to_str().context("invalid boot policy")?;
    let vm = fs::read_to_string("/sys/class/dmi/id/product_uuid")?;
    let disk = device_for(binding, vm.trim())?;
    ensure!(
        !managed() || delegation::policy().is_some(),
        "managed boot requires delegation"
    );
    let device = fs::metadata(Path::new("/dev/disk/by-uuid").join(disk))?;
    let root = fs::symlink_metadata(BASE)?;
    ensure!(
        device.file_type().is_block_device()
            && root.is_dir()
            && device.rdev() == root.dev()
            && root.dev() != fs::metadata("/")?.dev(),
        "unverified hosted state device"
    );
    Ok(Some(digest(serde_json::to_vec(&(
        binding,
        root.ino(),
        epoch().context("missing policy")?,
    ))?)))
}

#[cfg(test)]
#[test]
fn hosted_assignment_is_exact() {
    let vm = "11111111-1111-1111-1111-111111111111";
    let disk = "22222222-2222-2222-2222-222222222222";
    let good = format!("once:{vm}:{disk}");
    assert_eq!(device_for(&good, vm).unwrap(), disk);
    assert!(device_for(&good, disk).is_err());
    for bad in [
        format!("always:{vm}:{disk}"),
        format!("{good}:extra"),
        format!("once:{vm}:../sda"),
        format!("once:{vm}:00000000-0000-0000-0000-000000000000"),
    ] {
        assert!(device_for(&bad, vm).is_err());
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const INPUT: &[u8] = include_bytes!("../../../../validation/hosted-site/policy.json");

    #[test]
    fn unit_and_policy_must_agree() {
        let unit = |key: &str| {
            matches!(key, "SKIFFLET_HOSTED_SITE" | "SKIFFLET_OFFLINE").then(|| "1".into())
        };
        assert!(check_controller(false, |_| None).is_ok());
        assert!(check_controller(true, unit).is_ok());
        assert!(check_controller(false, unit).is_err());
        for missing in ["SKIFFLET_HOSTED_SITE", "SKIFFLET_OFFLINE"] {
            assert!(check_controller(true, |k| if k == missing { None } else { unit(k) }).is_err());
        }
        for &key in CONFLICTS {
            assert!(
                check_controller(true, |k| if k == key { Some("".into()) } else { unit(k) })
                    .is_err()
            );
        }
    }

    #[test]
    fn a_closed_file_grants_one_revision_and_no_standalone_authority() {
        let p = decode(INPUT).unwrap();
        let site = p.site.as_ref().unwrap();
        let model = site.model();
        let expected: Value = serde_json::from_str(include_str!(
            "../../../../validation/hosted-site/normalized.json"
        ))
        .unwrap();
        assert_eq!(model, expected);
        let grant = &p.projects[&digest(serde_json::to_vec(&model).unwrap())];
        assert_eq!(p.projects.len(), 1);
        assert_eq!(grant.users.len(), 1);
        assert_eq!(grant.users["web"], 65532);
        assert!(grant.secrets.is_empty() && grant.output.is_none());
        assert!(!p.allow_compose_mounts && !p.allow_stateful_compose && !p.allow_terminal);
        assert!(!p.permits(&[]) && !p.permits(&["id"]) && !p.job_resources());
        let project = api::OciProject::parse(&model).unwrap();
        assert!(!project.stateful() && project.jobs.len() == 1);
        let job = &project.jobs[0];
        assert!(p.grants(&job.options) && site.admits(&model));
        assert!(job.mounts.is_empty() && !job.writable && job.secret.is_none());
        assert_eq!(
            job.options.controls(),
            [
                ("pids.max", "32".into()),
                ("memory.max", "67108864".into()),
                ("cpu.max", "50000 100000".into())
            ]
        );
        assert_eq!(p.canonical(&site.image).unwrap(), site.image);
        assert!(p
            .canonical(&format!("example/site@sha256:{}", "b".repeat(64)))
            .is_err());
    }

    #[test]
    fn invalid_or_mixed_input_fails_closed() {
        for bad in [
            "example/site:latest",
            "example/site",
            "example/site@sha256:ff",
            "*/site@sha256:aa",
        ] {
            let mut input: Value = serde_json::from_slice(INPUT).unwrap();
            input["hosted_site"]["image"] = json!(bad);
            assert!(decode(&serde_json::to_vec(&input).unwrap()).is_err());
        }
        for key in [
            "allow_commands",
            "allow_terminal",
            "projects",
            "job_ports",
            "allow_compose_mounts",
        ] {
            let mut input: Value = serde_json::from_slice(INPUT).unwrap();
            input[key] = json!(true);
            assert!(decode(&serde_json::to_vec(&input).unwrap()).is_err());
        }
        let mixed = std::str::from_utf8(INPUT)
            .unwrap()
            .replace("\"sample\"", "\"other\",\"project\":\"sample\"");
        assert!(decode(mixed.as_bytes()).is_err());
    }

    #[test]
    fn reject_cross_project_access_and_mutations_at_the_controller() {
        let site = decode(INPUT).unwrap().site.unwrap();
        let model = site.model();
        assert!(site.allows(&Operation::Compose {
            project: model.clone(),
            action: api::ComposeAction::Up {
                request: "key".into()
            }
        }));
        assert!(!site.allows(&Operation::Run {
            image: site.image.clone(),
            request: "key".into(),
            options: Default::default(),
            command: vec![]
        }));
        assert!(!site.allows(&Operation::Terminal {
            image: site.image.clone(),
            request: "key".into(),
            options: Default::default()
        }));
        let mut wrong = model.clone();
        wrong["name"] = json!("neighbor");
        assert!(!site.admits(&wrong));
        wrong = model.clone();
        wrong["services"]["extra"] = model["services"]["web"].clone();
        assert!(!site.admits(&wrong));
        for (key, change) in [
            ("image", json!("example/site:latest")),
            ("user", json!("0:0")),
            ("entrypoint", json!(["/bin/sh"])),
            ("command", json!(["arg"])),
            ("read_only", json!(false)),
            ("volumes", json!([api::compose_bind()])),
            (
                "volumes",
                json!([{"source":"other","target":"/data","type":"volume"}]),
            ),
            ("secrets", json!(["token"])),
            ("environment", json!({"KEY":"value"})),
            ("networks", json!({"other":null})),
            ("ports", json!([])),
            ("mem_limit", json!("65m")),
            ("cpus", json!("1")),
            ("pids_limit", json!(33)),
            ("healthcheck", json!({"test":["CMD","id"]})),
        ] {
            let mut bad = model.clone();
            bad["services"]["web"][key] = change;
            assert!(!site.admits(&bad), "{key}");
        }
        let mut bad = model.clone();
        bad["services"]["web"]["ports"][0]["host_ip"] = json!("0.0.0.0");
        assert!(!site.admits(&bad));
        assert!(site.allows(&Operation::Pull {
            image: site.image.clone()
        }));
        assert!(!site.allows(&Operation::Pull {
            image: "example/site:latest".into()
        }));
        assert!(!site.allows(&Operation::Catalog { project: None }));
        assert!(!site.allows(&Operation::VolumeCreate {
            name: "disk".into()
        }));
        assert!(!site.allows(&Operation::Compose {
            project: model,
            action: api::ComposeAction::Restart {
                service: None,
                request: "key".into()
            }
        }));
    }

    #[test]
    fn only_the_engine_supplies_the_executor_path() {
        let site = decode(INPUT).unwrap().site.unwrap();
        let mut env = vec![];
        assert!(site.executor_env(&mut env, &["PATH=/bin".into()]).is_err());
        assert!(env.is_empty());
        site.executor_env(&mut env, &[]).unwrap();
        assert_eq!(env, ["PATH=/"]);
        assert!(site.executor_env(&mut env, &[]).is_err());
        assert!(site.executor_env(&mut vec!["X=1".into()], &[]).is_err());
    }

    #[test]
    fn image_metadata_cannot_add_code_or_storage() {
        let site = decode(INPUT).unwrap().site.unwrap();
        let cfg = json!({"User":"65532:65532","Entrypoint":["/site"]});
        site.check_image(&cfg).unwrap();
        for (key, val) in [
            ("User", json!("0")),
            ("User", json!("65532:0")),
            ("Volumes", json!({"/work":{}})),
            ("Healthcheck", json!({"Test":["CMD","id"]})),
            ("Entrypoint", json!(["/bin/sh"])),
            ("Env", json!(["X=1"])),
            ("Cmd", json!(["extra"])),
        ] {
            let mut bad = cfg.clone();
            bad[key] = val;
            assert!(site.check_image(&bad).is_err(), "{key}");
        }
    }
}
