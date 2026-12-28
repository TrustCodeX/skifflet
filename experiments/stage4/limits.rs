//! Hooks enabled only in the stage 4 build of the fixed launcher.
use super::{checkpoint, publish, Result};
use serde_json::json;
use std::{fs, path::Path, process};

pub fn policy(template: String, case: &str) -> String {
    if case == "pids" {
        // Only this fixture can use the x86-64 fork syscall. No clone flags or new namespaces.
        template.replace("\"pause\",", "\"fork\", \"pause\",")
    } else {
        template
    }
}

pub fn before_setup(case: &str, node: &Path) -> Result<()> {
    assert!(matches!(
        case,
        "neighbor" | "deny" | "cpu" | "memory" | "pids" | "missing" | "controller"
    ));
    assert!(!node.join("workload").try_exists()?);
    checkpoint("traced")?;
    Ok(())
}

pub fn delegate(case: &str, node: &Path) -> Result<()> {
    if case == "controller" {
        // Withdraw only from this service's children, leaving the unit limit in force.
        fs::write(node.join("cgroup.subtree_control"), "-pids")?;
        assert_eq!(fs::read_to_string(node.join("pids.max"))?.trim(), "128");
    }
    Ok(())
}

fn reject(header: &str, reason: &str) -> Result<()> {
    publish("rejected", &format!("{header}reason={reason}\n"))?;
    process::exit(78);
}

pub fn admit(case: &str, leaf: &Path, header: &str) -> Result<()> {
    if !leaf.join("pids.max").try_exists()? {
        return reject(header, "no-pids-controller");
    }
    assert_ne!(case, "controller", "denial was not effective");
    Ok(())
}

pub fn confirm_leaf(case: &str, leaf: &Path, header: &str) -> Result<()> {
    if case == "missing" {
        // Lose the empty leaf after applying limits and before calling the library.
        fs::remove_dir(leaf)?;
    }
    if !leaf.try_exists()? {
        return reject(header, "missing-leaf");
    }
    assert!(fs::read_to_string(leaf.join("cgroup.procs"))?.is_empty());
    Ok(())
}

pub fn snapshot(case: &str, cg: &str, header: &str) -> Result<()> {
    if matches!(case, "missing" | "controller") {
        return Ok(());
    }
    let leaf = Path::new("/sys/fs/cgroup").join(&cg[1..]).join("workload");
    let mut data = json!({"identity":header});
    for name in [
        "memory.events.local",
        "pids.events",
        "cpu.stat",
        "cgroup.events",
    ] {
        data[name] = fs::read_to_string(leaf.join(name))?.into();
    }
    // Keep even an unexpected final counter for diagnosis. The verifier checks populated=0.
    publish("counters", &data.to_string())?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn fork_is_scoped_to_the_pid_limit_test() {
        let template = include_str!("../stage1/config.template.json");
        for case in [
            "neighbor",
            "deny",
            "cpu",
            "memory",
            "pids",
            "controller",
            "missing",
        ] {
            let text = policy(template.into(), case);
            let spec: serde_json::Value = serde_json::from_str(&text).unwrap();
            let names = spec["linux"]["seccomp"]["syscalls"][0]["names"]
                .as_array()
                .unwrap();
            assert_eq!(names.iter().any(|v| v == "fork"), case == "pids");
            assert!(!names
                .iter()
                .any(|v| v == "socket" || v == "clone" || v == "clone3"));
        }
    }
}
