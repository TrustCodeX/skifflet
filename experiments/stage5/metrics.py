"""Derive one row per observed engine window for paired inspection."""
import csv
import json
import sys
from statistics import median

from analysis import report, unique_fields


def derive(rows):
    # Require the complete matching plan, even when inspecting just one density.
    report(iter(rows))
    for row in rows:
        if row["phase"] == "clean":
            clean = row["host_used_kib"]
            continue
        if row["phase"] == "idle":
            idle = row["host_used_kib"]
        n = row["density"]
        yield dict(
            round=row["round"], position=row["position"], engine=row["engine"], density=n,
            host_above_clean_kib=row["host_used_kib"] - clean,
            host_increment_per_job_kib=(row["host_used_kib"] - idle) / n if n else None,
            host_used_kib=row["host_used_kib"], cpu_busy_ppm=row["cpu_busy_ppm"],
            engine_pss_kib=sum(row[r + "_pss_kib"] for r in ("controller", "runtime", "shim")),
            shim_pss_kib=row["shim_pss_kib"], workload_pss_kib=row["workload_pss_kib"],
            systemd_pss_kib=row["systemd_pss_kib"], journal_pss_kib=row["journal_pss_kib"],
            engine_cgroup_kib=row["engine_cgroup_kib"], workload_cgroup_kib=row["workload_cgroup_kib"],
            median_ready_us=median(row["ready_us"]) if n else None,
            median_release_us=median(row["release_us"]) if n else None,
            recovery_us=row["recovery_us"],
        )


if __name__ == "__main__":
    with open(sys.argv[1]) as source:
        windows = list(derive([json.loads(line, object_pairs_hook=unique_fields) for line in source]))
    writer = csv.DictWriter(sys.stdout, fieldnames=list(windows[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows(windows)
