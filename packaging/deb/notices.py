"""Collect license texts directly from the locked Rust dependency sources."""

import json
import subprocess
from pathlib import Path


def output(*args):
    return subprocess.check_output(args, text=True).strip()


graph = json.loads(
    output(
        "cargo",
        "metadata",
        "--manifest-path",
        "experiments/stage9/Cargo.toml",
        "--locked",
        "--offline",
        "--format-version",
        "1",
        "--features",
        "alpha",
        "--filter-platform",
        "x86_64-unknown-linux-gnu",
    )
)
for p in sorted(graph["packages"], key=lambda x: (x["name"], x["version"])):
    name = p["name"]
    if name == "skifflet":
        continue
    root = Path(p["manifest_path"]).parent
    print(f"\n{name} {p['version']} ({p['license'] or p['license_file']})")
    print(f"https://crates.io/api/v1/crates/{name}/{p['version']}/download")
    files = sorted(
        f
        for f in root.iterdir()
        if f.is_file()
        and f.name.lower().startswith(("license", "notice", "copying", "unlicense"))
    )
    if not files:
        print("Authors:", ", ".join(p["authors"]))
        if p["license"] == "Apache-2.0":
            print("See the Apache License in copyright.")
        elif name == "prctl" and p["license"] == "MIT":
            print("Copyright", ", ".join(p["authors"]))
            print(Path("packaging/deb/MIT.txt").read_text())
        else:
            raise ValueError(f"Review license for {name}")
    for f in files:
        print(f.name)
        print(f.read_text())
