"""Offline regression checks. No process creation, cgroup operations or VM required."""
import json
from pathlib import Path
import unittest

import audit


class Evidence(unittest.TestCase):
    def setUp(self):
        self.before = dict(cpu=1, pids=0, oom=0, kills=0, memory=0, populated=1)
        self.after = dict(self.before, populated=0)
        self.kill = ("signal", "killed", "KILL")

    def test_signal_alone_cannot_prove_oom(self):
        with self.assertRaises(ValueError):
            audit.outcome("memory", self.kill, self.before, self.after)

    def test_external_oom_does_not_establish_local_pressure(self):
        with self.assertRaises(ValueError):
            audit.outcome("memory", self.kill, self.before, dict(self.after, kills=1))

    def test_local_oom_and_attribution(self):
        end = dict(self.after, memory=19, oom=1, kills=1)
        for kind in ("signal", "oom-kill"):
            audit.outcome("memory", (kind, "killed", "KILL"), self.before, end)
        with self.assertRaises(ValueError):
            audit.outcome("memory", ("timeout", "killed", "KILL"), self.before, end)

    def test_cpu_throttling_requires_delta(self):
        with self.assertRaises(ValueError):
            audit.outcome("cpu", audit.OK, self.before, self.after)
        audit.outcome("cpu", audit.OK, self.before, dict(self.after, cpu=2))

    def test_exhausted_tasks_need_forced_stop_and_counter(self):
        forced = ("timeout", "killed", "KILL")
        audit.outcome("pids", forced, self.before, dict(self.after, pids=1))
        for result, end in [(forced, self.after), (self.kill, dict(self.after, pids=1))]:
            with self.assertRaises(ValueError):
                audit.outcome("pids", result, self.before, end)

    def test_leaks_or_neighbor_pressure(self):
        for fields in (dict(populated=1), dict(pids=1), dict(memory=1), dict(cpu=0)):
            with self.assertRaises(ValueError):
                audit.outcome("neighbor", audit.OK, self.before, dict(self.after, **fields))

    def test_rejection_is_not_an_application_exit(self):
        for case in audit.REJECT:
            with self.assertRaises(ValueError):
                audit.outcome(case, audit.OK, None, None)

    def test_old_boot_requires_separate_outcomes(self):
        with self.assertRaises(ValueError):
            audit.previous_boot("same", "same", None)
        self.assertEqual(audit.previous_boot("old", "new", None),
                         dict(state="interrupted", exit=None, replace=False))
        old = dict(boot="old", result="success", kind="exited", status="0")
        self.assertEqual(audit.previous_boot("old", "new", old)["exit"], list(audit.OK))
        with self.assertRaises(ValueError):
            audit.previous_boot("old", "new", dict(old, boot="new"))

    def test_no_fork_in_other_fixtures(self):
        template = (Path(__file__).parent.parent / "stage1/config.template.json").read_text()
        for case in (*audit.CASES, "neighbor"):
            spec = json.loads(audit.config(template, "1" * 32, case))
            names = spec["linux"]["seccomp"]["syscalls"][0]["names"]
            self.assertEqual(names.count("fork"), int(case == "pids"))
            self.assertFalse(set(names) & {"socket", "mkdir", "clone", "clone3"})
        with self.assertRaises(ValueError):
            audit.config(template, "../other", "pids")


class Mutations(unittest.TestCase):
    def setUp(self):
        self.unit = "skifflet-test.service"
        self.node = "/sys/fs/cgroup/skifflet.slice/" + self.unit

    def test_own_writes(self):
        lines = [f'openat(AT_FDCWD, "{self.node}/workload/cpu.max", O_WRONLY) = 3',
                 f'write(3<{self.node}/workload/cpu.max>, "50000 100000", 12) = 12',
                 f'mkdir("{self.node}/workload", 0755) = 0']
        self.assertEqual(audit.mutations(lines, self.unit), ["workload/cpu.max", "workload/cpu.max", "workload"])

    def test_attempts_count_even_if_denied(self):
        for line in ['openat(AT_FDCWD, "/sys/fs/cgroup/cgroup.subtree_control", O_WRONLY) = -1 EROFS',
                     'write(3</sys/fs/cgroup/skifflet.slice/cgroup.procs>, "1", 1) = -1 EPERM',
                     f'openat(3<{self.node}>, "../cpu.max", O_RDWR) = -1 EROFS',
                     f'mkdir("{self.node}-other/workload", 0755) = -1 EROFS',
                     f'rmdir("{self.node}/.control") = -1 EPERM']:
            with self.assertRaises(ValueError):
                audit.mutations([line], self.unit)

    def test_paths_in_logs_and_reads_are_not_writes(self):
        lines = ['write(2<socket:[4]>, "/sys/fs/cgroup/test", 19) = 19',
                 'openat(AT_FDCWD, "/sys/fs/cgroup/cgroup.controllers", O_RDONLY) = 3']
        self.assertEqual(audit.mutations(lines, self.unit), [])


class Streams(unittest.TestCase):
    def setUp(self):
        self.rows = [(n, f"stage4 {kind} {n}") for n in range(1, 11) for kind in ("out", "err")]
        self.rows += [(11, f"stage4 {kind} end 10") for kind in ("out", "err")]
        self.windows = [(1, 4), (5, 9)]

    def test_neighbor(self):
        self.assertEqual(audit.streams(self.rows, self.windows), 10)

    def test_gap_duplicate_and_missing_tail(self):
        for data in (self.rows[1:], self.rows[:4]+self.rows[2:], self.rows[:-1]):
            with self.assertRaises(ValueError):
                audit.streams(data, self.windows)

    def test_no_output_during_fault(self):
        with self.assertRaises(ValueError):
            audit.streams(self.rows, [(10, 50)])


if __name__ == "__main__":
    unittest.main()
