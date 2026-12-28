//! Validate the command bundle independently before handing it to Youki.
use crate::Result;
use serde_json::Value;
use sha2::{Digest, Sha256};
use std::{fs, os::unix::fs::MetadataExt, path::Path};

pub fn verify(bundle: &Path, name: &str, template: &str) -> Result<()> {
    let expected_hash = match name {
        "alpine" | "alpine-tty" | "alpine-net" => {
            "9f13dddddf82f22c0c3083dba22cf37d40838323dc29c65f92e475431c4f73c0"
        }
        "busybox" => "15724c3b3db1d66291db9d5b81ba18327e549a9bb84f6f58f788764ec918828e",
        _ => return Err("unknown command image".into()),
    };
    let root = bundle.join("rootfs");
    let program = root.join("bin/busybox");
    assert!(fs::symlink_metadata(root.join("bin"))?.is_dir());
    let meta = fs::symlink_metadata(&program)?;
    assert!(meta.is_file() && meta.uid() == 0 && meta.mode() & 0o6222 == 0);
    assert_eq!(
        format!("{:x}", Sha256::digest(fs::read(program)?)),
        expected_hash
    );
    assert_eq!(crate::value("STAGE1_FIXTURE"), expected_hash);

    let raw = fs::read("/opt/skifflet-stage1/command.json")?;
    assert!(raw.len() <= 16384);
    let request: Vec<String> = serde_json::from_slice(&raw)?;
    assert!((1..=64).contains(&request.len()) && !request[0].is_empty());
    assert!(request.iter().all(|arg| !arg.contains('\0')));
    let config: Value = serde_json::from_slice(&fs::read(bundle.join("config.json"))?)?;
    let args: Vec<String> = serde_json::from_value(config["process"]["args"].clone())?;
    assert!(args.len() == request.len() && args[1..] == request[1..]);
    let policy: Value = serde_json::from_str(include_str!("command-policy.json"))?;
    let path = policy["env"][0]
        .as_str()
        .unwrap()
        .strip_prefix("PATH=")
        .unwrap();
    assert!(path.split(':').any(|dir| {
        args[0] == format!("{dir}/{}", request[0])
            || (args[0] == request[0] && Path::new(&args[0]).parent() == Some(Path::new(dir)))
    }));
    assert!(args[0].starts_with('/') && !args[0].split('/').any(|s| s == "." || s == ".."));
    let mut expected: Value = serde_json::from_str(template)?;
    assert_eq!(
        expected["linux"]["readonlyPaths"],
        serde_json::json!(["/dev"])
    );
    expected["linux"]["readonlyPaths"] = serde_json::json!([]);
    assert_eq!(expected["mounts"][1]["destination"], "/dev");
    expected["mounts"][1]["options"] =
        serde_json::json!(["nosuid", "noexec", "mode=555", "size=1m"]);
    expected["process"]["args"] = config["process"]["args"].clone();
    expected["process"]["env"] = policy["env"].clone();
    for key in ["rlimits", "syscalls"] {
        let section = if key == "rlimits" {
            &mut expected["process"]
        } else {
            &mut expected["linux"]["seccomp"]
        };
        section[key]
            .as_array_mut()
            .unwrap()
            .extend(policy[key].as_array().unwrap().iter().cloned());
    }
    if matches!(name, "alpine-tty" | "alpine-net") {
        assert_eq!(request, ["sh"]);
        assert_eq!(args, ["/bin/sh"]);
        let shell = &policy["shell"];
        let env = if name == "alpine-net" {
            let net = &policy["alpineNetwork"];
            expected["root"]["readonly"] = Value::Bool(false);
            expected["process"]["user"] = net["user"].clone();
            assert_eq!(expected["process"]["rlimits"][1]["type"], "RLIMIT_FSIZE");
            expected["process"]["rlimits"][1] = net["limit"].clone();
            for device in expected["linux"]["devices"].as_array_mut().unwrap() {
                device["uid"] = Value::from(65534);
            }
            expected["linux"]["seccomp"]["syscalls"]
                .as_array_mut()
                .unwrap()
                .extend(net["rules"].as_array().unwrap().iter().cloned());
            &net["env"]
        } else {
            &shell["env"]
        };
        expected["process"]["terminal"] = Value::Bool(true);
        expected["process"]["env"]
            .as_array_mut()
            .unwrap()
            .extend(env.as_array().unwrap().iter().cloned());
        expected["mounts"]
            .as_array_mut()
            .unwrap()
            .push(shell["mount"].clone());
        expected["linux"]["seccomp"]["syscalls"]
            .as_array_mut()
            .unwrap()
            .push(shell["rule"].clone());
    }
    assert!(config == expected, "unexpected command policy");
    Ok(())
}
