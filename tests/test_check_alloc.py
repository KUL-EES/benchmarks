"""Tests for schedulers/slurm/check_alloc.py, on fake node topologies (no Slurm needed).

    python3 tests/test_check_alloc.py
"""

import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "..", "schedulers", "slurm", "check_alloc.py")
sys.path.insert(0, os.path.dirname(SCRIPT))
import check_alloc  # noqa: E402


def topology(nnuma, ccds_per_numa, cores_per_ccd, smt=False):
    """[[cpu, core, numa, l3], ...] numbered like Linux: cores first, SMT siblings after."""
    ncores = nnuma * ccds_per_numa * cores_per_ccd
    topo = []
    for core in range(ncores):
        ccd = core // cores_per_ccd
        numa = ccd // ccds_per_numa
        topo.append([core, core, numa, ccd])
        if smt:
            topo.append([core + ncores, core, numa, ccd])
    return sorted(topo)


DENSE = topology(8, 3, 16)   # zen5_dense: 384 cores, NUMA 48, CCD 16
HIMEM = topology(8, 3, 8)    # zen5_himem: 192 cores, NUMA 24, CCD 8


def node(topo, cores, host="hc001"):
    """A probe result for a job that holds `cores` (with their SMT siblings)."""
    cores = set(cores)
    return {"host": host, "cpus": sorted(c for c, core, _, _ in topo if core in cores), "topo": topo}


class AlignmentRule(unittest.TestCase):
    def check(self, topo, cores, align="auto"):
        n = check_alloc.Node(node(topo, cores))
        return n.check(n.cores, align)[0]

    def test_dense(self):
        self.assertTrue(self.check(DENSE, range(32, 48)))         # 16 cores = one CCD
        self.assertFalse(self.check(DENSE, range(40, 56)))        # 16 cores over 2 CCDs
        self.assertTrue(self.check(DENSE, range(32, 40)))         # 8 cores inside one CCD
        self.assertTrue(self.check(DENSE, range(32, 56)))         # 24 cores packed in 2 CCDs
        self.assertTrue(self.check(DENSE, range(0, 48)))          # 48 cores = one NUMA domain
        self.assertFalse(self.check(DENSE, range(24, 72)))        # 48 cores over 2 NUMA domains
        self.assertFalse(self.check(DENSE, range(32, 80)))        # 3 whole CCDs, but over 2 NUMA domains
        self.assertTrue(self.check(DENSE, range(0, 96)))          # 2 whole NUMA domains

    def test_himem_ccds_far_apart(self):
        # seen on sofia: 16 cores as two whole CCDs in different NUMA domains
        self.assertTrue(self.check(HIMEM, list(range(64, 72)) + list(range(168, 176))))

    def test_forced_units(self):
        self.assertTrue(self.check(DENSE, range(32, 48), align="numa"))   # inside one NUMA domain
        self.assertFalse(self.check(DENSE, range(40, 56), align="numa"))  # 16 cores over 2 NUMA domains
        self.assertTrue(self.check(DENSE, range(0, 48), align="ccd"))     # 3 whole CCDs
        self.assertFalse(self.check(DENSE, range(8, 56), align="ccd"))    # 48 cores over 4 CCDs

    def test_smt_masks_include_siblings(self):
        topo = topology(8, 3, 16, smt=True)
        n = check_alloc.Node(node(topo, range(32, 48)))
        self.assertTrue(n.check(n.cores, "auto")[0])
        self.assertEqual(n.mask([32]), hex((1 << 32) | (1 << (32 + 384))))


class ParseLscpu(unittest.TestCase):
    def test_old_and_new_cache_columns(self):
        old = "# CPU,Core,Node,L1d:L1i:L2:L3\n0,0,0,0:0:0:0\n17,17,1,17:17:17:5\n"
        new = "# CPU,Core,Node,,L1d,L1i,L2,L3\n0,0,0,,0,0,0,0\n17,17,1,,17,17,17,5\n"
        self.assertEqual(check_alloc.parse_lscpu(old), [[0, 0, 0, 0], [17, 17, 1, 5]])
        self.assertEqual(check_alloc.parse_lscpu(new), [[0, 0, 0, 0], [17, 17, 1, 5]])


class GatherProbes(unittest.TestCase):
    """Several nodes: one srun task per node, each writing its probe to its own file."""

    def gather(self, nnodes, files):
        """gather_probes() with srun replaced: it writes `files(tmpdir)` (name -> text)."""
        def fake_run(cmd, **kwargs):
            out = next(a for a in cmd if a.startswith("--output="))[len("--output="):]
            tmp = os.path.dirname(out)
            self.assertEqual(os.path.basename(out), "%N.out")
            for name, text in files.items():
                with open(os.path.join(tmp, name), "w") as f:
                    f.write(text)
            return subprocess.CompletedProcess(cmd, 0)
        with tempfile.TemporaryDirectory() as work, \
                mock.patch.dict(os.environ, {"SLURM_JOB_NUM_NODES": str(nnodes)}), \
                mock.patch.object(check_alloc.subprocess, "run", side_effect=fake_run):
            probes = check_alloc.gather_probes(os.path.join(work, "check_alloc.py"))
            self.assertEqual(os.listdir(work), [])  # the probe files are removed
        return probes

    def test_long_lines_of_many_nodes(self):
        hosts = [f"hc{i:03d}" for i in range(8)]
        probes = [node(DENSE, range(192), h) for h in hosts]  # lines of several kB
        files = {f"{p['host']}.out": "srun: some message\n" + json.dumps(p) + "\n" for p in probes}
        self.assertEqual(self.gather(8, files), probes)

    def test_missing_node_is_an_error(self):
        files = {"hc000.out": json.dumps(node(DENSE, range(4), "hc000")) + "\n"}
        with self.assertRaises(RuntimeError):
            self.gather(2, files)


class Main(unittest.TestCase):
    """main() in a temporary work directory, with the node probe replaced."""

    def setUp(self):
        self.cwd = os.getcwd()
        self.dir = tempfile.mkdtemp()
        self.env = mock.patch.dict(os.environ, {"SLURM_SUBMIT_DIR": self.dir, "SLURM_JOB_ID": "100"})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        os.chdir(self.cwd)
        shutil.rmtree(self.dir, ignore_errors=True)

    def run_main(self, probes, *args):
        with mock.patch.object(sys, "argv", ["check_alloc.py", *args]), \
                mock.patch.object(check_alloc, "gather_probes", return_value=probes), \
                contextlib.redirect_stdout(io.StringIO()):
            return check_alloc.main(check_alloc.parse_args())

    def path(self, *p):
        return os.path.join(self.dir, *p)

    def test_aligned_writes_masks(self):
        rc = self.run_main([node(DENSE, range(0, 48))], "--nsubjobs=3", "--subjob-ntasks-per-node=16")
        self.assertEqual(rc, 0)
        self.assertEqual(sorted(os.listdir(self.path("alloc"))),
                         ["subjob_1.cpubind", "subjob_2.cpubind", "subjob_3.cpubind"])
        masks = open(self.path("alloc", "subjob_2.cpubind")).read().strip()
        self.assertTrue(masks.startswith("mask_cpu:"))
        self.assertEqual(masks[len("mask_cpu:"):].split(","), [hex(1 << c) for c in range(16, 32)])

    def test_subjob_file_names_match_seq_w(self):
        rc = self.run_main([node(DENSE, range(0, 192))], "--nsubjobs=12", "--subjob-ntasks-per-node=16")
        self.assertEqual(rc, 0)
        self.assertIn("subjob_01.cpubind", os.listdir(self.path("alloc")))

    def fake_slurm(self, squeue_states=("PENDING", "RUNNING"), sbatch_out="12345;sofia\n"):
        """subprocess.run stand-in: sbatch prints a job id, squeue the given states in turn."""
        states = list(squeue_states)
        calls = []

        def run(cmd, **kw):
            calls.append((cmd, kw))
            if cmd[0] == "squeue":
                return subprocess.CompletedProcess(cmd, 0, stdout=(states.pop(0) if states else "") + "\n")
            return subprocess.CompletedProcess(cmd, 0, stdout=sbatch_out, stderr="")
        return run, calls

    def test_misaligned_resubmits_and_holds_until_started(self):
        run, calls = self.fake_slurm()
        with mock.patch.object(check_alloc.subprocess, "run", side_effect=run), \
                mock.patch.object(check_alloc.time, "sleep"), \
                mock.patch.dict(os.environ, {"SLURM_CONF": "/etc/slurm/x.conf"}):
            rc = self.run_main([node(DENSE, range(24, 72))], "--nsubjobs=1", "--delay=30")
        self.assertEqual(rc, check_alloc.RESUBMITTED)
        self.assertEqual(open(self.path("job.id")).read(), "12345\n")
        self.assertFalse(os.path.exists(self.path("job.failure")))
        (sbatch, kw), *squeues = calls
        self.assertEqual(sbatch, ["sbatch", "--parsable", "--begin=now+30", "job.slurm"])
        env = kw["env"]
        self.assertEqual([k for k in env if k.startswith(("SLURM_", "SRUN_"))], ["SLURM_CONF"])
        self.assertEqual([c[0][:4] for c in squeues], [["squeue", "-h", "-j", "12345"]] * 2)

    def test_resubmit_uses_the_submit_command(self):
        run, calls = self.fake_slurm()
        with mock.patch.object(check_alloc.subprocess, "run", side_effect=run), \
                mock.patch.object(check_alloc.time, "sleep"):
            self.run_main([node(DENSE, range(24, 72))], "--submit-cmd=sbatch --parsable --qos=high")
        self.assertEqual(calls[0][0][:3], ["sbatch", "--parsable", "--qos=high"])

    def test_hold_gives_up_after_the_time_limit(self):
        run, calls = self.fake_slurm(squeue_states=["PENDING"] * 100)
        clock = iter(range(0, 10000, 10))   # every call to time.time() advances 10 s
        with mock.patch.object(check_alloc.subprocess, "run", side_effect=run), \
                mock.patch.object(check_alloc.time, "sleep"), \
                mock.patch.object(check_alloc.time, "time", side_effect=lambda: next(clock)):
            rc = self.run_main([node(DENSE, range(24, 72))], "--delay=30")
        self.assertEqual(rc, check_alloc.RESUBMITTED)
        self.assertLessEqual(len(calls) - 1, 10)   # squeue calls within delay + 60 = 90 s

    def test_several_subjobs_need_an_aligned_job_too(self):
        # 3 whole CCDs, but in two NUMA domains: each subjob has its own CCD, yet the job
        # must be one whole domain, so that the 3 subjobs always share one (comparable results)
        run, calls = self.fake_slurm()
        with mock.patch.object(check_alloc.subprocess, "run", side_effect=run), \
                mock.patch.object(check_alloc.time, "sleep"):
            rc = self.run_main([node(DENSE, range(32, 80))], "--nsubjobs=3", "--subjob-ntasks-per-node=16")
        self.assertEqual(rc, check_alloc.RESUBMITTED)
        self.assertFalse(os.path.exists(self.path("alloc")))

    def resubmit_command(self, probes, previous_log=""):
        """Run a misaligned attempt after `previous_log`; return the sbatch command."""
        with open(self.path("job.alloc.log"), "w") as f:
            f.write(previous_log)
        run, calls = self.fake_slurm()
        with mock.patch.object(check_alloc.subprocess, "run", side_effect=run), \
                mock.patch.object(check_alloc.time, "sleep"):
            self.assertEqual(self.run_main(probes), check_alloc.RESUBMITTED)
        return calls[0][0]

    def test_first_misaligned_attempt_on_a_node_excludes_nothing(self):
        cmd = self.resubmit_command([node(DENSE, range(24, 72), "hc001")])
        self.assertFalse([c for c in cmd if c.startswith("--exclude")])
        self.assertIn("misaligned on hc001\n", open(self.path("job.alloc.log")).read())

    def test_second_misaligned_attempt_on_a_node_excludes_it(self):
        # the ping-pong seen on sofia: two attempts on the same node, alternating allocations
        cmd = self.resubmit_command([node(DENSE, range(24, 72), "hc001")],
                                    "misaligned on hc001\nmisaligned on hc007\n")
        self.assertIn("--exclude=hc001", cmd)
        self.assertLess(cmd.index("--exclude=hc001"), cmd.index("job.slurm"))
        self.assertIn("excluding hc001", open(self.path("job.alloc.log")).read())

    def test_excludes_every_node_with_repeated_attempts(self):
        cmd = self.resubmit_command([node(DENSE, range(24, 72), "hc002")],
                                    "misaligned on hc001\nmisaligned on hc002\nmisaligned on hc001\n")
        self.assertIn("--exclude=hc001,hc002", cmd)

    def test_one_subjob_needs_an_aligned_job(self):
        # the same cores for one 48-core subjob: two NUMA domains, so misaligned
        run, calls = self.fake_slurm()
        with mock.patch.object(check_alloc.subprocess, "run", side_effect=run), \
                mock.patch.object(check_alloc.time, "sleep"):
            rc = self.run_main([node(DENSE, range(32, 80))], "--nsubjobs=1")
        self.assertEqual(rc, check_alloc.RESUBMITTED)

    def test_blocks_sharing_a_ccd_are_fine_if_each_is_packed(self):
        # 2 x 24 cores in 3 CCDs: each block touches 2 CCDs, as few as possible
        rc = self.run_main([node(DENSE, range(0, 48))], "--nsubjobs=2", "--subjob-ntasks-per-node=24")
        self.assertEqual(rc, 0)

    def test_impossible_layout_fails_before_any_resubmission(self):
        # 12-core blocks cannot each stay inside a 16-core CCD; misaligned allocation
        with mock.patch.object(check_alloc.subprocess, "run") as run:
            rc = self.run_main([node(DENSE, range(24, 72))], "--nsubjobs=4", "--subjob-ntasks-per-node=12")
        self.assertEqual(rc, 1)
        self.assertTrue(os.path.exists(self.path("job.failure")))
        run.assert_not_called()

    def test_retry_cap_fails(self):
        with open(self.path("job.id"), "w") as f:
            f.write("1\n2\n3\n")
        rc = self.run_main([node(DENSE, range(24, 72))], "--max-attempts=3")
        self.assertEqual(rc, 1)
        self.assertTrue(os.path.exists(self.path("job.failure")))

    def test_impossible_subjob_layout_fails(self):
        # an aligned NUMA domain, but 12-core subjobs cannot each sit inside a 16-core CCD
        rc = self.run_main([node(DENSE, range(0, 48))], "--nsubjobs=4", "--subjob-ntasks-per-node=12")
        self.assertEqual(rc, 1)
        self.assertTrue(os.path.exists(self.path("job.failure")))

    def test_masks_differing_between_nodes_is_misaligned(self):
        probes = [node(DENSE, range(0, 16), "hc001"), node(DENSE, range(16, 32), "hc002")]
        rc = self.run_main(probes, "--dry-run")
        self.assertEqual(rc, 1)
        self.assertFalse(os.path.exists(self.path("alloc")))

    def test_rounded_up_job_uses_only_its_subjob_cores(self):
        # 1 x 16 cores in a job rounded up to one whole NUMA domain (48 cores): aligned,
        # the subjob gets the first CCD, the other 32 cores stay idle
        rc = self.run_main([node(DENSE, range(48, 96))], "--nsubjobs=1",
                           "--subjob-ntasks-per-node=16", "--round-cores=48")
        self.assertEqual(rc, 0)
        masks = open(self.path("alloc", "subjob_1.cpubind")).read().strip()
        self.assertEqual(masks[len("mask_cpu:"):].split(","), [hex(1 << c) for c in range(48, 64)])
        log = open(self.path("job.alloc.log")).read()
        self.assertIn("32 of 48 allocated cores idle", log)
        self.assertNotIn("WARNING", log)

    def test_rounded_up_job_must_be_whole_numa_domains(self):
        # the 48 cores over 2 NUMA domains: another job could share both; even though the
        # subjob's 16 cores would fit in one CCD, the job is resubmitted
        run, calls = self.fake_slurm()
        with mock.patch.object(check_alloc.subprocess, "run", side_effect=run), \
                mock.patch.object(check_alloc.time, "sleep"):
            rc = self.run_main([node(DENSE, range(24, 72))], "--nsubjobs=1",
                               "--subjob-ntasks-per-node=16", "--round-cores=48")
        self.assertEqual(rc, check_alloc.RESUBMITTED)

    def test_rounded_up_weak_scaling_packs_subjobs(self):
        # 4 x 16 cores rounded up to 2 NUMA domains: subjobs 1-3 fill domain 0, subjob 4
        # gets the first CCD of domain 1
        rc = self.run_main([node(DENSE, range(96, 192))], "--nsubjobs=4",
                           "--subjob-ntasks-per-node=16", "--round-cores=48")
        self.assertEqual(rc, 0)
        masks = open(self.path("alloc", "subjob_4.cpubind")).read().strip()
        self.assertEqual(masks[len("mask_cpu:"):].split(","), [hex(1 << c) for c in range(144, 160)])

    def test_rounding_unit_differing_from_lscpu_is_logged(self):
        rc = self.run_main([node(DENSE, range(0, 48))], "--nsubjobs=1",
                           "--subjob-ntasks-per-node=16", "--round-cores=24")
        self.assertEqual(rc, 0)
        self.assertIn("WARNING: the job was rounded up to multiples of 24 cores",
                      open(self.path("job.alloc.log")).read())

    def test_align_none_does_nothing(self):
        self.assertEqual(self.run_main([], "--align=none"), 0)
        self.assertEqual(os.listdir(self.dir), [])


class UnexpectedError(unittest.TestCase):
    """The script itself, with an lscpu that prints garbage: the job must fail, not hang."""

    def test_crash_writes_failure_file(self):
        with tempfile.TemporaryDirectory() as d:
            bindir = os.path.join(d, "bin")
            os.mkdir(bindir)
            with open(os.path.join(bindir, "lscpu"), "w") as f:
                f.write("#!/bin/sh\necho 0,0,garbage\n")
            os.chmod(os.path.join(bindir, "lscpu"), 0o755)
            env = dict(os.environ, PATH=bindir + os.pathsep + os.environ["PATH"],
                       SLURM_SUBMIT_DIR=d, SLURM_JOB_ID="1", SLURM_JOB_NUM_NODES="1")
            p = subprocess.run([sys.executable, SCRIPT, "--align=auto"], env=env, cwd=d,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            self.assertEqual(p.returncode, 1)
            self.assertTrue(os.path.exists(os.path.join(d, "job.failure")))
            self.assertIn("FATAL: unexpected error", open(os.path.join(d, "job.alloc.log")).read())


if __name__ == "__main__":
    unittest.main()
