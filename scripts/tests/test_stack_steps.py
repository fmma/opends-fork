# SPDX-License-Identifier: BSD-3-Clause
"""The stack steps on a drive that is with userspace before a job, as on a
machine that keeps its drives on vfio-pci. A directory stands in for sysfs
and for /run/homi, and stubs for the steps that touch a real stack."""

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
BDF = "0000:4b:00.0"
STEPS = ("check_stack_down.sh", "unbind_nvme.sh", "homi_stack_down.sh")
STUB = '#!/bin/sh\necho "$(basename "$0")" >> "$(dirname "$0")/called"\n'


class Steps(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.dev = self.tmp / "sys" / BDF
        (self.tmp / "run").mkdir()
        (self.tmp / "drivers").mkdir()
        self.dev.mkdir(parents=True)
        (self.dev / "resource0").touch()
        for name in STEPS:
            text = (REPO / "tasks/steps" / name).read_text()
            text = text.replace("/sys/bus/pci/devices", str(self.tmp / "sys"))
            (self.tmp / name).write_text(text.replace("/run/homi", str(self.tmp / "run")))
        for name in ("clear_homi_stack.sh", "rebind_nvme.sh"):
            (self.tmp / name).write_text(STUB)
        for f in self.tmp.glob("*.sh"):
            f.chmod(0o755)

    def on(self, driver):
        (self.tmp / "drivers" / driver).mkdir(exist_ok=True)
        (self.dev / "driver").unlink(missing_ok=True)
        (self.dev / "driver").symlink_to(self.tmp / "drivers" / driver)

    def step(self, name, *args):
        return subprocess.run([self.tmp / name, *args], capture_output=True,
                              text=True).returncode

    def called(self):
        f = self.tmp / "called"
        return f.read_text().split() if f.exists() else []

    def test_the_check_takes_a_drive_on_nvme_or_free_with_userspace(self):
        for driver in ("nvme", "vfio-pci", "uio_pci_generic"):
            self.on(driver)
            self.assertEqual(self.step("check_stack_down.sh", BDF), 0, driver)

    def test_the_check_refuses_a_drive_without_a_driver(self):
        self.assertEqual(self.step("check_stack_down.sh", BDF), 1)

    def test_the_check_refuses_a_drive_that_a_process_holds(self):
        self.on("vfio-pci")
        with open(self.dev / "resource0") as held:
            holder = subprocess.Popen(["sleep", "30"], stdin=held)
            self.addCleanup(holder.wait)
            self.addCleanup(holder.kill)
            self.assertEqual(self.step("check_stack_down.sh", BDF), 1)

    def test_a_drive_with_userspace_is_reset_and_stays(self):
        self.on("vfio-pci")
        self.assertEqual(self.step("unbind_nvme.sh", BDF, self.tmp / "mnt"), 0)
        self.assertEqual((self.dev / "reset").read_text(), "1\n")
        self.assertFalse((self.dev / "remove").exists())

    def test_the_drive_goes_back_to_nvme_only_when_it_came_from_there(self):
        for record, expected in ((None, []), ("vfio-pci", []), ("nvme", ["rebind_nvme.sh"])):
            (self.tmp / "called").unlink(missing_ok=True)
            if record:
                (self.tmp / "run/nvme_driver").write_text(record + "\n")
            self.assertEqual(self.step("homi_stack_down.sh", BDF), 0)
            self.assertEqual(self.called()[1:], expected, record)
            self.assertFalse((self.tmp / "run/nvme_driver").exists())


if __name__ == "__main__":
    unittest.main()
