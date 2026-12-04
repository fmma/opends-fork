#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
"""Record the state of a target before a job, and put the target back after.

A job on a machine of somebody else leaves it as it found it. save() records
what a job can change: the loaded modules, the drive's driver, the mounts,
the hugepages, the CPU governors, the GPU's persistence mode, the stack's
processes, and the files of the directories a build or a run writes to
outside its own. restore() unloads the modules loaded since, mounts what a
job unmounted, puts /run/homi back, removes the run's directory, and names
every difference that is left.
It removes nothing else: a file it does not know is reported, not deleted.
scripts/cijoe_job.py calls both.
"""

import os
import shlex
import subprocess
import sys
import tomllib
from pathlib import Path

from _helpers import fail, ok

SSH = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10"]
# Where a build or a run writes outside its own directories, if anywhere
DIRS = ("/root", "/etc", "/usr/local", "/opt", "/var/cache", "/var/tmp",
        "/usr/lib/systemd/system", "/run/homi", "/dev/shm")
SHOWN = 20
# The tests put a directory here in place of /, and no module is unloaded then
SYSROOT = os.environ.get("OPENDS_SYSROOT", "")

# Runs on the target as root: sections of lines, "## name" before each.
PROBE = r"""
BDF=$1
SKIP=$2
R=$3
dev=$R/sys/bus/pci/devices/$BDF
echo "## modules"
cut -d' ' -f1 "$R/proc/modules" | sort
echo "## drive"
echo "driver $(basename "$(readlink "$dev/driver" 2> /dev/null)" 2> /dev/null)"
echo "driver_override $(cat "$dev/driver_override" 2> /dev/null)"
echo "## mounts"
findmnt -rno TARGET,SOURCE | sort
echo "## hugepages"
for f in "$R"/sys/kernel/mm/hugepages/*/nr_hugepages; do
	[ ! -e "$f" ] || echo "$f $(cat "$f")"
done
echo "## cpu governors"
sort "$R"/sys/devices/system/cpu/cpu*/cpufreq/scaling_governor 2> /dev/null | uniq -c
echo "## gpu persistence"
nvidia-smi --query-gpu=index,persistence_mode --format=csv,noheader 2> /dev/null
echo "## stack"
pgrep -a -x 'homid|xnvme-homi|xnvme-qublk|xal-server' | sort
echo "## files"
for d in %(dirs)s; do
	find "$R$d" -xdev -path "$SKIP" -prune -o -printf '%%p\t%%y\t%%s\t%%T@\n' 2> /dev/null
done
find "$R/tmp" -mindepth 1 -maxdepth 1 ! -path "$SKIP" -printf '%%p\t%%y\t0\t0\n' 2> /dev/null
""" % {"dirs": " ".join(DIRS)}


class Target:
    """The root login of the transport config, and the drive of the test config."""

    def __init__(self, config_dir):
        with open(Path(config_dir) / "transport.toml", "rb") as f:
            ssh = tomllib.load(f)["cijoe"]["transport"]["ssh"]
        with open(Path(config_dir) / "test.toml", "rb") as f:
            self.bdf = tomllib.load(f)["test"]["nvme_bdf"]
        self.login = [*SSH, f"{ssh['username']}@{ssh['hostname']}"]

    def run(self, script, *args, check=True):
        """Run a script on the target; its output, or its status without check."""
        r = subprocess.run(
            [*self.login, "bash", "-s", "--", *map(shlex.quote, map(str, args))],
            input=script, capture_output=True, text=True)
        if r.returncode and check:
            fail(f"on the target: {r.stderr.strip()}")
            sys.exit(1)
        return r.stdout if check else r.returncode

    def probe(self, skip):
        return self.run(PROBE, self.bdf, skip, SYSROOT)


def sections(text):
    out, name = {}, None
    for line in text.splitlines():
        if line.startswith("## "):
            name = line[3:]
            out[name] = []
        elif name:
            out[name].append(line)
    return out


def differences(before, after):
    """What after has that before has not, and the reverse, as lines to print."""
    b, a = sections(before), sections(after)
    out = []
    for name in b:
        if name == "files":
            continue
        gone = sorted(set(b[name]) - set(a.get(name, [])))
        new = sorted(set(a.get(name, [])) - set(b[name]))
        out += [f"{name}: was {x!r}" for x in gone]
        out += [f"{name}: is {x!r}" for x in new]
    old = {x.split("\t")[0]: x.split("\t")[1:] for x in b.get("files", [])}
    now = {x.split("\t")[0]: x.split("\t")[1:] for x in a.get("files", [])}
    out += [f"new: {p}" for p in sorted(set(now) - set(old))]
    out += [f"gone: {p}" for p in sorted(set(old) - set(now))]
    # a directory changes with what is in it, which the lines above name
    out += [f"changed: {p}" for p in sorted(set(old) & set(now))
            if old[p] != now[p] and old[p][0] != "d"]
    return out


def save(target, run_dir):
    """The state of the target before a job that has run_dir for itself."""
    # the stack's logs are overwritten by a run, so they are kept
    target.run('mkdir -p "$1/state" "$1/tmp"\n'
               '[ ! -d "$2/run/homi" ] || cp -a "$2/run/homi" "$1/state/run-homi"',
               run_dir, SYSROOT)
    return target.probe(run_dir)


def restore(target, run_dir, before):
    """Put the target back and remove run_dir; the differences that are left."""
    was, now = sections(before), sections(target.probe(run_dir))
    new = sorted(set(now["modules"]) - set(was["modules"]))
    # a job ends with the drive on the kernel driver and not mounted
    mounts = [m.split(" ", 1) for m in sorted(set(was["mounts"]) - set(now["mounts"]))]
    target.run(r"""
# twice: a module goes only after the ones that use it
for _ in 1 2; do
	for m in %s; do [ -n "$2" ] || modprobe -r "$m" 2> /dev/null; done
done
[ -n "$2" ] || { %s; }
rm -rf "$2/run/homi"
[ ! -d "$1/state/run-homi" ] || cp -a "$1/state/run-homi" "$2/run/homi"
rm -rf -- "$1"
""" % (" ".join(map(shlex.quote, new)),
       "; ".join(["true"] + [f"mount {shlex.quote(dev)} {shlex.quote(at)}"
                             for at, dev in mounts if dev.startswith("/dev/")])),
               run_dir, SYSROOT)
    found = differences(before, target.probe(run_dir))
    if not found:
        ok("the target is as it was before the job")
        return found
    for line in found[:SHOWN]:
        print(line)
    if len(found) > SHOWN:
        print(f"... and {len(found) - SHOWN} more")
    fail(f"the target is not as it was before the job: {len(found)} differences")
    return found
