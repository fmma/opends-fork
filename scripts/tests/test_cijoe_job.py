# SPDX-License-Identifier: BSD-3-Clause
"""cijoe_job.py against stub commands: the steps it takes from the workflow,
that the stack comes down when a step fails or the run is interrupted, and
that it notices what a job leaves on the machine."""

import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import tomllib
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

import cijoe_job

# Logs its name; fails, hangs or litters when the environment names it.
# cijoe is named by its output directory, which tells the check from the teardown.
STUB = """#!/bin/sh
key=$(basename "$0")
[ "$key" = cijoe ] && key=$4
echo "$key" >> "$STUB_LOG"
[ "$key" = cijoe-output-check ] && cat configs/transport.toml > "$STUB_LOG.transport"
[ "$STUB_HANG" = "$key" ] && sleep 60
[ "$STUB_FAIL" = "$key" ] && exit 3
if [ "$STUB_LITTER" = "$key" ]; then
	touch "$OPENDS_SYSROOT/etc/leftover"
	echo new > "$OPENDS_SYSROOT/run/homi/homi.log"
fi
exit 0
"""
STUBS = ("tree/scripts/rsync.py", "tree/scripts/setup_deps.py",
         "tree/scripts/build.py", "tree/scripts/run_tests.py",
         "tree/scripts/bench/run.py", "tree/scripts/bench/report.py",
         "tree/scripts/bench/results.py", "bin/cijoe")
# ssh [-o <option>]... <host> <command>...: the machine is this one
SSH = """#!/bin/sh
while [ "$1" = -o ]; do shift 2; done
shift
exec sh -c "$*"
"""
TRANSPORT = """[cijoe.transport.ssh]
hostname = "localhost"
username = "root"
key_filename = "/nonexistent"
"""
TEST = """[test]
nvme_bdf = "0000:00:00.0"
mount_point = "/mnt/datasets"
"""
ALL = ["rsync.py", "cijoe-output-check", "setup_deps.py", "build.py", "run.py",
       "report.py", "results.py", "cijoe-output-teardown"]


class Workflow(unittest.TestCase):
    def test_the_steps_of_a_job_are_the_workflow_s(self):
        cijoe = ("cijoe -m -s -o cijoe-output-%s -c configs/transport.toml "
                 "-c configs/deps.toml -c configs/test.toml ")
        self.assertEqual(cijoe_job.steps(cijoe_job.jobs()["bench"]), [
            (None, 'cp "${OPENDS_CI_CONFIG_DIR:-$HOME/.config/opends-ci}"'
                   "/{test,transport}.toml configs/", None),
            (None, "scripts/rsync.py", None),
            ("check", cijoe % "check" + "tasks/test.yaml check_stack_down", None),
            (None, "scripts/setup_deps.py", None),
            (None, "scripts/build.py", None),
            (None, "scripts/bench/run.py --suite opends --io-threads 1", None),
            (None, "scripts/bench/report.py", None),
            (None, "scripts/bench/results.py", None),
            (None, cijoe % "teardown" + "tasks/bench_opends.yaml homi_stack_down "
                   "cpu_governor_restore", "check"),
        ])

    def test_a_job_without_a_report_has_no_report_steps(self):
        cmds = [cmd for _, cmd, _ in cijoe_job.steps(cijoe_job.jobs()["test-full"])]
        self.assertIn("scripts/run_tests.py", cmds)
        self.assertNotIn("scripts/bench/results.py", cmds)

    def test_every_path_of_a_job_is_in_the_run_directory(self):
        doc = tomllib.loads(cijoe_job.TEST_TOML.format(
            d="/run-dir", nvme_bdf="0000:01:00.0", mount_point="/mnt"))
        paths = [v for table in doc.values() for k, v in table.items()
                 if k not in ("nvme_bdf", "mount_point")]
        self.assertEqual(len(paths), 6)
        self.assertEqual([p for p in paths if not p.startswith("/run-dir/")], [])

    def test_the_models_a_job_names(self):
        named = [m["name"] for m, _ in cijoe_job.models(
            cijoe_job.jobs()["bench-model-load-llama-cpp"])]
        self.assertEqual(named, ["Qwen3-14B-Q6_K.gguf"])
        self.assertEqual(list(cijoe_job.models(cijoe_job.jobs()["bench"])), [])


class Run(unittest.TestCase):
    def setUp(self):
        self.base = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.base)
        self.tree = self.base / "tree"
        for f in ("scripts/cijoe_job.py", "scripts/host_check.py",
                  "scripts/host_state.py", "scripts/_helpers.py",
                  ".github/workflows/ci.yml",
                  ".github/workflows/run-on-nvme-cuda.yml"):
            (self.tree / f).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(REPO / f, self.tree / f)
        for f in STUBS:
            (self.base / f).parent.mkdir(parents=True, exist_ok=True)
            (self.base / f).write_text(STUB)
            (self.base / f).chmod(0o755)
        (self.base / "bin/ssh").write_text(SSH)
        (self.base / "bin/ssh").chmod(0o755)
        (self.tree / "configs").mkdir()
        (self.base / "pairs/box").mkdir(parents=True)
        (self.base / "pairs/box/test.toml").write_text(TEST)
        (self.base / "pairs/box/transport.toml").write_text(TRANSPORT)
        self.log = self.base / "log"
        self.log.touch()
        self.sysroot = self.base / "sysroot"
        for d in ("proc", "etc", "tmp", "run/homi"):
            (self.sysroot / d).mkdir(parents=True)
        (self.sysroot / "proc/modules").write_text("nvme 1 0 - Live 0x0\n")
        (self.sysroot / "run/homi/homi.log").write_text("old\n")

    def start(self, *args, **stub):
        env = {**os.environ, "STUB_LOG": str(self.log), "HOME": str(self.base),
               "OPENDS_SYSROOT": str(self.sysroot),
               "OPENDS_CI_CONFIG_DIR": str(self.base / "pairs"),
               "PATH": f"{self.base / 'bin'}:{os.environ['PATH']}", **stub}
        p = subprocess.Popen(
            [sys.executable, str(self.tree / "scripts/cijoe_job.py"),
             "--no-host-check", "box", *args],
            env=env, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        self.addCleanup(p.stdout.close)
        return p

    def ran(self):
        return self.log.read_text().split()

    def test_every_step_in_order_and_nothing_left(self):
        p = self.start("bench")
        out = p.communicate()[0]
        self.assertEqual(p.returncode, 0)
        self.assertEqual(self.ran(), ALL)
        self.assertIn("OK: the target is as it was before the job", out)
        self.assertEqual(len(list((self.base / "opends-runs/box").iterdir())), 1)
        self.assertEqual(list((self.tree / "configs").iterdir()), [])
        used = tomllib.loads(Path(f"{self.log}.transport").read_text())
        self.assertEqual(used["cijoe"]["run"]["env"], {
            "CCACHE_DISABLE": "1", "TMPDIR": f"{self.sysroot}/tmp/opends-run/tmp"})
        self.assertFalse((self.sysroot / "tmp/opends-run").exists())

    def test_a_failed_step_ends_the_job_and_the_stack_comes_down(self):
        self.assertEqual(self.start("bench", STUB_FAIL="build.py").wait(), 1)
        self.assertEqual(self.ran(), ALL[:4] + ALL[-1:])

    def test_no_teardown_when_the_stack_check_fails(self):
        self.assertEqual(
            self.start("bench", STUB_FAIL="cijoe-output-check").wait(), 1)
        self.assertEqual(self.ran(), ALL[:2])

    def test_an_interrupted_job_brings_the_stack_down(self):
        p = self.start("bench", STUB_HANG="run.py")
        for _ in range(100):
            if "run.py" in self.ran():
                break
            time.sleep(0.1)
        p.send_signal(signal.SIGTERM)
        self.assertEqual(p.wait(timeout=20), 1)
        self.assertEqual(self.ran(), ALL[:5] + ALL[-1:])

    def test_a_job_that_leaves_something_on_the_machine_fails(self):
        p = self.start("bench", STUB_LITTER="run.py")
        out = p.communicate()[0]
        self.assertEqual(p.returncode, 3)
        self.assertIn(f"new: {self.sysroot}/etc/leftover", out)
        listed = next((self.base / "opends-runs/box").iterdir()) / "not-as-found.txt"
        self.assertIn(f"new: {self.sysroot}/etc/leftover", listed.read_text())
        self.assertEqual((self.sysroot / "run/homi/homi.log").read_text(), "old\n")

    def test_another_command_in_place_of_the_job_s(self):
        self.assertEqual(self.start("bench", "scripts/run_tests.py").wait(), 0)
        self.assertEqual(self.ran(), ALL[:4] + ["run_tests.py"] + ALL[5:])

    def test_output_of_an_earlier_run_is_in_the_way(self):
        (self.tree / "cijoe-output-bench").mkdir()
        self.assertEqual(self.start("bench").wait(), 1)
        self.assertEqual(self.ran(), [])


if __name__ == "__main__":
    unittest.main()
