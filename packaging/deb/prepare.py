"""Prepare the review drivers outside the .deb on the amd64 builder."""

import shutil
import subprocess
from pathlib import Path

source = Path("experiments")
out = Path("packaging/deb/target/review")
out.mkdir(exist_ok=True)


def copy(stage, name, target):
    shutil.copyfile(source / f"stage{stage}" / name, out / target)


def adapt(name, old, new):
    p = out / name
    code = p.read_text()
    if code.count(old) != 1:
        raise ValueError((name, old))
    p.write_text(code.replace(old, new))


copy(1, "run.py", "stage1.py")
copy(1, "config.template.json", "config.template.json")
copy(8, "trial.py", "trial.py")
copy(8, "audit.py", "audit.py")
copy(8, "review.py", "review.py")
copy(7, "results/impact.csv", "impact.csv")
subprocess.run(
    [
        "rustc",
        "--edition=2021",
        "-C",
        "linker=rust-lld",
        "-C",
        "opt-level=s",
        "-C",
        "panic=abort",
        "-C",
        "strip=symbols",
        "--cfg",
        'feature="stage8"',
        "--target",
        "x86_64-unknown-linux-musl",
        source / "stage1/fixture.rs",
        "-o",
        out / "fixture",
    ],
    check=True,
)
# Run the installed binary with the same intent and cgroup checks as its controller.
adapt("trial.py", "/var/lib/skifflet-stage8", "/var/lib/skifflet-alpha1")
adapt(
    "trial.py",
    "case=case,\n                invocation=token,",
    "case=case, id=token, profile=case, config_digest=config, schema=1,\n                invocation=token,",
)
adapt(
    "trial.py",
    'f"STAGE1_CASE={case}",',
    'f"STAGE1_CASE={case}", "-E", f"STAGE1_FIXTURE={digest(s.PAYLOAD)}",',
)
adapt(
    "stage1.py",
    'Path("/etc/debian_version").read_text().startswith("13."), "Debian 13 required"',
    'command("/usr/bin/skifflet", "doctor"), "profile required"',
)
adapt(
    "stage1.py",
    'version.startswith("systemd 257 ") and platform.release().startswith("6.12.")',
    'version.startswith(("systemd 257 ", "systemd 259 "))',
)
for stage in (9, 10):
    name = f"test{stage}.py"
    copy(stage, "trial.py", name)
    copy(stage, "audit.py", f"audit{stage}.py")
    code = (out / name).read_text()
    # Use the package service instead of a transient controller.
    a = code.index("def start():")
    b = code.index("    soon(", a)
    code = (
        code[:a] + 'def start():\n    command("systemctl", "start", UNIT)\n' + code[b:]
    )
    code = (
        code.replace(f"skifflet-stage{stage}.service", "skifflet.service")
        .replace(f"/opt/skifflet-stage{stage}", "/usr/lib/skifflet")
        .replace(f"skifflet-stage{stage}", "skifflet-alpha1")
    )
    (out / name).write_text(code)
adapt(
    "test9.py",
    'Path("/etc/debian_version").read_text().startswith("13.")',
    'command("/usr/bin/skifflet","doctor")',
)
adapt("test10.py", '(ROOT / "impact.csv")', 'Path(__file__).with_name("impact.csv")')
