//! A short-lived, single-threaded libcontainer caller for an already live job.
//! The shell joins the live target namespaces, policy and workload budget.
use super::*;
use libcontainer::{
    container::builder::ContainerBuilder,
    oci_spec::runtime::{LinuxSeccomp, Spec},
    syscall::syscall::SyscallType,
    workload::{default::DefaultExecutor, Executor, ExecutorError, ExecutorValidationError},
};
use std::{
    collections::HashMap,
    process::{Child, Command, Stdio},
};

pub fn spawn(i: &engine::Intent, key: &str) -> Result<Child> {
    ensure!(token(key) && i.terminal_job && i.capture && i.terminal.is_none());
    let child = host::fields(&fs::read_to_string(i.dir().join("created"))?)?;
    host::live(i, &child, false)?;
    Ok(Command::new(BIN)
        .arg("tenant")
        .current_dir(i.dir())
        .env_clear()
        .envs(i.env())
        .env("SKIFFLET_EXEC_KEY", key)
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .spawn()?)
}

const NAMESPACES: [&str; 6] = ["mnt", "ipc", "net", "pid", "uts", "cgroup"];
fn namespaces(pid: &str) -> Result<Vec<PathBuf>> {
    NAMESPACES
        .iter()
        .map(|name| Ok(fs::read_link(format!("/proc/{pid}/ns/{name}"))?))
        .collect()
}

#[derive(Clone)]
struct Guard {
    target: Vec<PathBuf>,
    filter: LinuxSeccomp,
}
impl Guard {
    fn enforce(&self) -> Result<()> {
        ensure!(
            namespaces("self")? == self.target,
            "tenant namespace mismatch"
        );
        // In this profile the main process creates its cgroup namespace
        // at the workload leaf. Reject a tenant in any other cgroup.
        ensure!(fs::read_to_string("/proc/self/cgroup")?.trim() == "0::/");
        let status = fs::read_to_string("/proc/self/status")?;
        for field in ["CapInh:", "CapPrm:", "CapEff:", "CapBnd:", "CapAmb:"] {
            ensure!(status.lines().any(|l| l
                .strip_prefix(field)
                .is_some_and(|s| s.trim() == "0000000000000000")));
        }
        // All prctl calls below act only on this new process.
        unsafe {
            ensure!(
                libc::getuid() == 65532
                    && libc::getgid() == 65532
                    && libc::getgroups(0, std::ptr::null_mut()) == 0
            );
            ensure!(libc::prctl(libc::PR_GET_NO_NEW_PRIVS, 0, 0, 0, 0) == 1);
            ensure!(libc::prctl(libc::PR_SET_PDEATHSIG, libc::SIGKILL, 0, 0, 0) == 0);
        }
        // The 0.9.0 tenant builder reconstructs Linux without the original
        // seccomp section. Install the verified init policy before exec.
        ensure!(libcontainer::seccomp::initialize_seccomp(&self.filter)?.is_none());
        ensure!(
            unsafe { libc::prctl(libc::PR_GET_SECCOMP, 0, 0, 0, 0) }
                == libc::SECCOMP_MODE_FILTER as i32
        );
        Ok(())
    }
}
impl Executor for Guard {
    fn validate(&self, spec: &Spec) -> std::result::Result<(), ExecutorValidationError> {
        DefaultExecutor {}.validate(spec)
    }
    fn exec(&self, spec: &Spec) -> std::result::Result<(), ExecutorError> {
        if self.enforce().is_err() {
            // Never enter image code if the tenant lost any required restriction.
            unsafe { libc::_exit(125) }
        }
        DefaultExecutor {}.exec(spec)
    }
}

pub fn run(i: &engine::Intent) -> Result<()> {
    let key = env::var("SKIFFLET_EXEC_KEY")?;
    ensure!(
        token(&key) && terminal::owned(&key) && i.terminal_job && i.capture && i.terminal.is_none()
    );
    ensure!(hub::current() && hub::policy().is_some_and(|p| p.allow_terminal));
    let child = host::fields(&fs::read_to_string("created")?)?;
    let shell = store::process(&i.profile, &["sh".into()], true, &i.options)?;
    ensure!(shell.args.len() == 1 && shell.args[0].ends_with("/sh") && shell.script.is_none());
    let config = i.config();
    ensure!(fs::read_to_string("bundle/config.json")? == config);
    let spec: Spec = serde_json::from_str(&config)?;
    let filter = spec
        .linux()
        .as_ref()
        .and_then(|l| l.seccomp().clone())
        .context("missing filter")?;
    let target = namespaces(&child["pid"])?;
    host::live(i, &child, false)?;
    let env = HashMap::from([
        ("TERM".into(), "dumb".into()),
        ("PS1".into(), "skifflet-exec:$ ".into()),
        ("HISTFILE".into(), "/dev/null".into()),
    ]);
    // No supplementary groups from the supervisor may enter the tenant.
    ensure!(unsafe { libc::setgroups(0, std::ptr::null()) } == 0);
    let (pid, pty) = ContainerBuilder::new(i.id.clone(), SyscallType::default())
        .with_root_path(i.dir().join("runtime"))?
        .with_preserved_fds(0)
        .with_executor(Guard { filter, target })
        .with_console_socket(Some(api::console_path(&key)))
        .as_tenant()
        .with_tty(true)
        .with_detach(true)
        .as_sibling(false)
        .with_container_args(shell.args)
        .with_env(env)
        .with_user(Some(65532))
        .with_group(Some(65532))
        .with_no_new_privs(true)
        .build()?;
    ensure!(pty.is_none());
    let pid = pid.as_raw();
    ensure!(pid > 1);
    let until = Instant::now() + Duration::from_secs(60);
    let mut status = 0;
    loop {
        // This process is the sole waiter. Only signal a confirmed, unreaped child.
        let result = unsafe { libc::waitpid(pid, &mut status, libc::WNOHANG) };
        if result == pid {
            break;
        }
        ensure!(result == 0, "tenant wait failed");
        if !terminal::owned(&key) || Instant::now() >= until {
            unsafe {
                libc::kill(pid, libc::SIGKILL);
            }
        }
        thread::sleep(Duration::from_millis(15));
    }
    let code = if libc::WIFEXITED(status) {
        libc::WEXITSTATUS(status)
    } else {
        128 + libc::WTERMSIG(status)
    };
    std::process::exit(code);
}
