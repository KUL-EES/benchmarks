#!/usr/bin/env python3
"""Check that a Slurm job's CPU allocation is aligned to whole CCDs (L3 caches)
or NUMA domains, and plan one CCD/NUMA-aligned CPU mask set per subjob.

Alignment rule for a set of n cores ("auto" mode): the unit is a CCD if
n < NUMA domain size, else a NUMA domain. The set is aligned iff the number of
units it touches equals ceil(n / unit_size): small sets lie inside one unit,
exact multiples fill whole units, other sizes are packed into the fewest units.

Which sets must be aligned: the job's cores on each node, and each subjob's block
of cores. With several subjobs this fixes their placement, so that results are
comparable: e.g. 3 subjobs of one CCD each always share one whole NUMA domain
(and thus its memory bandwidth), never spread over three. Subjob blocks are cut
from the job's cores sorted by (NUMA domain, CCD, core); cores after the last block
stay idle (the job's cores per node are rounded up to whole NUMA domains, see
slurm_alloc_round_cores in scheduler.yaml, so that no other job shares a NUMA domain
with the benchmark; the job is then checked as whole NUMA domains). Before looking at the
actual allocation, the blocks are also checked on the most compact allocation
possible on the node: if they cannot be aligned even there, retrying cannot help
and the job fails at once.

If the allocation is misaligned, a replacement job is submitted (with the same
submit command as JUBE uses), and this job keeps its cores until the replacement
has started (at most --delay + 60 s), so that Slurm cannot hand the same cores to
the replacement. Each misaligned attempt is logged as "misaligned on <nodes>";
a node that appears there EXCLUDE_AFTER times is excluded for the replacement,
so that replacements do not alternate between the same misaligned allocations
on a node whose free cores do not change.

Exit codes (used by job.slurm):
  0  aligned; alloc/subjob_<NN>.cpubind written (or --align none)
  3  misaligned: a replacement job was submitted; this job must stop quietly
  1  failure: the failure file was touched (retry cap reached / subjob layout
     impossible / unexpected error, e.g. unparsable lscpu output or a failed
     probe step). job.slurm treats any code other than 0 and 3 as a failure, so
     a script that cannot even start (exit 1 from Python) also fails the job.
"""

RESUBMITTED = 3
EXCLUDE_AFTER = 2   # misaligned attempts on a node before replacements avoid it

import argparse
import datetime
import json
import math
import os
import shutil
import socket
import re
import shlex
import subprocess
import sys
import tempfile
import time
import traceback


# --------------------------------------------------------------------------- probe
def parse_lscpu(out):
    """[[cpu, core, numa node, L3 id], ...] from `lscpu -p=CPU,CORE,NODE,CACHE`."""
    topo = []
    for line in out.splitlines():
        if not line or line.startswith("#"):
            continue
        # The cache levels are one "L1d:L1i:L2:L3" field in older util-linux and
        # separate columns ("CPU,Core,Node,,L1d,L1i,L2,L3") in newer; L3 is last.
        fields = line.split(",")
        cpu, core, node = fields[:3]
        l3 = fields[-1].split(":")[-1] if len(fields) > 3 else ""
        topo.append([int(cpu), int(core), int(node or 0), int(l3 or 0)])
    return topo


def probe():
    """Return this node's allowed CPUs and topology (runs on every node)."""
    out = subprocess.run(["lscpu", "-p=CPU,CORE,NODE,CACHE"], check=True,
                         stdout=subprocess.PIPE, universal_newlines=True).stdout
    return {"host": socket.gethostname(),
            "cpus": sorted(os.sched_getaffinity(0)),
            "topo": parse_lscpu(out)}


def gather_probes(script):
    """Probe every node of the job. The batch step holds the whole allocation of
    the first node; other nodes are probed with a one-task-per-node step. That
    step needs --whole: without it, a 1-task step only gets part of a
    non-contiguous allocation (seen on sofia with Slurm 25.11)."""
    nnodes = int(os.environ.get("SLURM_JOB_NUM_NODES", "1"))
    if nnodes == 1:
        return [probe()]
    env = {k: v for k, v in os.environ.items()
           if k not in ("SLURM_CPUS_PER_TASK", "SRUN_CPUS_PER_TASK", "SLURM_TRES_PER_TASK")}
    # One output file per node (%N): through srun's own stdout, the long lines of
    # concurrent tasks can be interleaved in 2048-byte pieces (8 dense nodes, run 70).
    # The files go next to this script, in the work directory, which every node sees.
    with tempfile.TemporaryDirectory(prefix="probe.", dir=os.path.dirname(script)) as tmp:
        subprocess.run(
            ["srun", "--overlap", "--whole", f"--nodes={nnodes}", f"--ntasks={nnodes}",
             "--ntasks-per-node=1", "--cpu-bind=none", f"--output={tmp}/%N.out",
             sys.executable, script, "--probe"],
            check=True, env=env)
        probes = []
        for name in sorted(os.listdir(tmp)):
            with open(os.path.join(tmp, name)) as f:
                probes += [json.loads(line) for line in f if line.startswith("{")]
    if len(probes) != nnodes:
        raise RuntimeError(f"node probe: {len(probes)} results for {nnodes} nodes")
    return probes


# --------------------------------------------------------------------------- topology
class Node:
    def __init__(self, p):
        self.host = p["host"]
        self.topo = p["topo"]
        allowed = set(p["cpus"])
        self.core_cpus = {}             # core -> [cpus] (only allowed cpus)
        self.core_numa, self.core_l3 = {}, {}
        numa_cores, l3_cores = {}, {}
        for cpu, core, numa, l3 in p["topo"]:
            numa_cores.setdefault(numa, set()).add(core)
            l3_cores.setdefault(l3, set()).add(core)
            self.core_numa[core], self.core_l3[core] = numa, l3
            if cpu in allowed:
                self.core_cpus.setdefault(core, []).append(cpu)
        self.ccd_size = max(len(c) for c in l3_cores.values())
        self.numa_size = max(len(c) for c in numa_cores.values())
        self.cores = sorted(self.core_cpus,
                            key=lambda c: (self.core_numa[c], self.core_l3[c], c))

    def all_free(self):
        """The same node with all its cores available (the most compact allocation
        of n cores is then all_free().cores[:n])."""
        return Node({"host": self.host, "cpus": [cpu for cpu, *_ in self.topo], "topo": self.topo})

    def check(self, cores, align):
        """Return (ok, description) for a set of cores."""
        n = len(cores)
        unit = align if align in ("ccd", "numa") else (
            "ccd" if n < self.numa_size else "numa")
        size = self.ccd_size if unit == "ccd" else self.numa_size
        of = self.core_l3 if unit == "ccd" else self.core_numa
        touched = {}
        for c in cores:
            touched[of[c]] = touched.get(of[c], 0) + 1
        need = math.ceil(n / size)
        desc = "{} cores, unit={} ({} cores), touched {} (need {}): {}".format(
            n, unit, size, len(touched), need,
            " ".join("{}{}:{}".format(unit, u, k) for u, k in sorted(touched.items())))
        return len(touched) == need, desc

    def mask(self, cores):
        m = 0
        for c in cores:
            for cpu in self.core_cpus[c]:
                m |= 1 << cpu
        return hex(m)


# --------------------------------------------------------------------------- main
def parse_args():
    ap = argparse.ArgumentParser()
    ap.add_argument("--probe", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--align", default="auto", choices=["none", "auto", "ccd", "numa"])
    ap.add_argument("--nsubjobs", default="1")
    ap.add_argument("--subjob-ntasks-per-node", default="")
    ap.add_argument("--cpus-per-task", default="1")
    ap.add_argument("--round-cores", default="",
                    help="NUMA domain size the job's cores per node were rounded up to "
                         "(from sinfo), compared with lscpu; empty: no rounding")
    ap.add_argument("--max-attempts", default="20",
                    help="total number of jobs (this one and its replacements) before giving up")
    ap.add_argument("--delay", default="30")
    ap.add_argument("--script", default="job.slurm")
    ap.add_argument("--submit-cmd", default="sbatch --parsable",
                    help="command to submit the replacement job (as JUBE's submit_cmd)")
    ap.add_argument("--id-file", default="job.id")
    ap.add_argument("--failure-file", default="job.failure")
    ap.add_argument("--log", default="job.alloc.log")
    ap.add_argument("--dry-run", action="store_true",
                    help="report only: never resubmit or touch the failure file")
    return ap.parse_args()


def main(a):
    if a.probe:
        print(json.dumps(probe()))
        return 0
    if a.align == "none":
        return 0

    workdir = os.environ.get("SLURM_SUBMIT_DIR", os.getcwd())
    os.chdir(workdir)
    shutil.rmtree("alloc", ignore_errors=True)  # no stale masks from earlier attempts
    jobid = os.environ.get("SLURM_JOB_ID", "?")
    nsub = int(a.nsubjobs or 1)
    cpt = int(a.cpus_per_task or 1)
    def log(msg):
        print(msg, flush=True)
        with open(a.log, "a") as logf:
            logf.write(msg + "\n")

    def fail(msg):
        log("FATAL: " + msg)
        if not a.dry_run:
            open(a.failure_file, "a").close()
        return 1

    log("=== {} job {} align={}".format(
        datetime.datetime.now().isoformat(timespec="seconds"), jobid, a.align))

    nodes = [Node(p) for p in gather_probes(os.path.abspath(__file__))]
    tpn = int(a.subjob_ntasks_per_node or len(nodes[0].cores) // (nsub * cpt))
    chunk = tpn * cpt

    # Can the subjob blocks be aligned at all on this node type?
    compact = nodes[0].all_free().cores[:nsub * chunk]
    if len(compact) < nsub * chunk or not all(
            nodes[0].check(compact[s * chunk:(s + 1) * chunk], a.align)[0] for s in range(nsub)):
        return fail("{} subjobs of {} cores cannot all be aligned on {} (CCD {} cores, NUMA "
                    "domain {} cores), not even on the most compact allocation; retrying cannot "
                    "help, fix the subjob sizes".format(
                        nsub, chunk, nodes[0].host, nodes[0].ccd_size, nodes[0].numa_size))

    if a.round_cores and int(a.round_cores) != nodes[0].numa_size:
        log("WARNING: the job was rounded up to multiples of {} cores (Slurm's cores per "
            "socket), but a NUMA domain of {} has {} cores".format(
                a.round_cores, nodes[0].host, nodes[0].numa_size))

    job_ok, layouts = True, []
    for node in nodes:
        ok, desc = node.check(node.cores, a.align)
        job_ok &= ok
        log("{} job: {} -> {}".format(node.host, desc, "OK" if ok else "MISALIGNED"))
        if nsub * chunk > len(node.cores):
            return fail("{}: {} subjobs x {} tasks x {} cpus > {} allocated cores".format(
                node.host, nsub, tpn, cpt, len(node.cores)))
        if nsub * chunk < len(node.cores):
            log("{}: {} of {} allocated cores idle (rounded up to whole NUMA domains)".format(
                node.host, len(node.cores) - nsub * chunk, len(node.cores)))
        layout = []
        for s in range(nsub):
            cores = node.cores[s * chunk:(s + 1) * chunk]
            sok, sdesc = node.check(cores, a.align)
            masks = [node.mask(cores[t * cpt:(t + 1) * cpt]) for t in range(tpn)]
            layout.append((sok, "mask_cpu:" + ",".join(masks)))
            log("{} subjob {}: {} -> {}".format(
                node.host, s + 1, sdesc, "OK" if sok else "MISALIGNED"))
        layouts.append(layout)

    same_masks = all([m for _, m in l] == [m for _, m in layouts[0]] for l in layouts)
    if not same_masks:
        log("subjob masks differ between nodes (mask_cpu cannot vary per node)")
    sub_ok = all(ok for l in layouts for ok, _ in l)

    if job_ok and sub_ok and same_masks:
        os.makedirs("alloc", exist_ok=True)
        width = len(str(nsub))  # matches `seq -w 1 $NSUBJOBS`
        for s, (_, m) in enumerate(layouts[0]):
            with open(os.path.join("alloc", "subjob_{:0{}d}.cpubind".format(s + 1, width)), "w") as f:
                f.write(m + "\n")
        log("ALIGNED")
        return 0

    if a.dry_run:
        log("MISALIGNED (dry run, not resubmitting)")
        return 1

    attempts = 0
    if os.path.exists(a.id_file):
        with open(a.id_file) as f:
            attempts = sum(1 for line in f if line.strip())
    if attempts >= int(a.max_attempts):
        return fail("misaligned after {} attempts (max {})".format(attempts, a.max_attempts))

    # Nodes with repeated misaligned attempts (this one included) are excluded.
    log("misaligned on " + ",".join(sorted({n.host for n in nodes})))
    exclude = nodes_to_exclude(a.log)
    extra = ["--exclude=" + ",".join(exclude)] if exclude else []

    # Submit the replacement (starting after --delay seconds), without the variables
    # inherited from this job (except the site's SLURM_CONF).
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("SLURM_", "SRUN_")) or k == "SLURM_CONF"}
    res = subprocess.run(shlex.split(a.submit_cmd) + extra + ["--begin=now+{}".format(a.delay), a.script],
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         universal_newlines=True, env=env)
    m = re.match(r"(\d+)", res.stdout.strip())
    if res.returncode != 0 or not m:
        return fail("resubmission failed: " + (res.stderr or res.stdout).strip())
    newid = m.group(1)
    with open(a.id_file, "a") as f:
        f.write(newid + "\n")
    hold = int(a.delay) + 60
    log("MISALIGNED: resubmitted as job {} (attempt {} of max {}){}; keeping these cores "
        "until it starts (at most {} s)".format(newid, attempts + 1, a.max_attempts,
                                                ", excluding " + ",".join(exclude) if exclude else "",
                                                hold))
    hold_until_started(newid, hold)
    return RESUBMITTED


def nodes_to_exclude(logfile):
    """Nodes named in at least EXCLUDE_AFTER "misaligned on" lines of the log."""
    counts = {}
    with open(logfile) as f:
        for line in f:
            if line.startswith("misaligned on "):
                for host in line.split()[2].split(","):
                    counts[host] = counts.get(host, 0) + 1
    return sorted(h for h, c in counts.items() if c >= EXCLUDE_AFTER)


def hold_until_started(jobid, timeout):
    """Wait until job `jobid` is no longer pending (or `timeout` seconds): while this
    job still holds its cores, Slurm cannot give the same cores to the replacement."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        res = subprocess.run(["squeue", "-h", "-j", jobid, "-o", "%T"], stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL, universal_newlines=True)
        if res.returncode != 0 or res.stdout.strip() != "PENDING":
            return
        time.sleep(5)


def fail_unexpected(a):
    """Any unexpected error must also stop the job with the failure file: exit code
    1 alone means "replacement submitted", and JUBE would wait forever."""
    msg = traceback.format_exc()
    sys.stderr.write(msg)
    if a.probe:  # on another node: the probing step fails, and the main check ends up here
        return 1
    workdir = os.environ.get("SLURM_SUBMIT_DIR", os.getcwd())
    try:
        with open(os.path.join(workdir, a.log), "a") as f:
            f.write("FATAL: unexpected error\n" + msg)
    finally:
        if not a.dry_run:
            open(os.path.join(workdir, a.failure_file), "a").close()
    return 1


if __name__ == "__main__":
    args = parse_args()
    try:
        sys.exit(main(args))
    except Exception:
        sys.exit(fail_unexpected(args))
