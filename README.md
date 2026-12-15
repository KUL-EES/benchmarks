# benchmarks

Strong- and weak-scaling benchmarks of the regional climate and land-surface
models CCLM, ICON, LIS and NU-WRF on VSC clusters, run with
[JUBE](https://apps.fz-juelich.de/jsc/jube/docu/index.html) on Slurm.

This repository has one test case, an idealised ICON aquaplanet
(`cases/icon/aquaplanet`); for the other models, bring your own cases.

## Setup

What is yours stays out of this repository: your Slurm accounts and model builds
(`local.yaml`), your test cases (`local_cases.yaml` and the case directories) and your
results (`runs/`). This repository has empty templates of both files.

### Recommended: your own repository, with this one as a submodule

Your own (e.g. private) git repository holds your settings, cases, notes and results;
this repository sits in it as the submodule `framework/`. `run.sh` finds your
repository, uses your `local.yaml` and `local_cases.yaml` instead of the templates, and
writes the results to your `runs/`. You get updates with `git pull` in `framework/`,
and you can contribute changes to this repository from there.

```
my-benchmarks/                 your repository
  framework/                   this repository (git submodule)
  local.yaml                   your accounts and modules
  local_cases.yaml             your cases: tag -> ../my_cases/<benchmark>/<case>
  my_cases/<benchmark>/<case>/ case.yaml + template/ (as cases/icon/aquaplanet)
  run.sh -> framework/run.sh
  leak_patterns.txt            (optional) what must never reach this repository
  runs/                        results (not in git)
```

1. **Create your repository** (e.g. an empty private project on your GitLab) and clone it:

   ```bash
   git clone <your repository URL> my-benchmarks && cd my-benchmarks
   ```

2. **Add this repository as a submodule,** a link to the shell script, and ignore the
   results:

   ```bash
   git submodule add https://github.com/KUL-EES/benchmarks.git framework
   ln -s framework/run.sh run.sh
   printf 'runs/\njube-*.log\n__pycache__/\n' > .gitignore
   ```

3. **Your settings:** copy the template and fill in your Slurm account per partition
   and, if you run LIS, NU-WRF or CCLM, the module directory and name of your own build
   (ICON is installed centrally):

   ```bash
   cp framework/local.yaml local.yaml      # then edit it
   ```

4. **Your cases** (optional): a case is a directory with a `case.yaml` (everything
   about this case: job sizes, simulated period, input data; see "Benchmark or case"
   below) and a `template/` directory (input files, namelist templates); see
   `framework/cases/icon/aquaplanet`. List them, with a tag each, in your
   `local_cases.yaml`; paths are relative to `framework/main.yaml`:

   ```bash
   cp framework/local_cases.yaml local_cases.yaml
   ```
   ```yaml
   include-path:
     - path:
         - {tag: icon+mycase, _: "../my_cases/icon/mycase"}
   ```

5. **The aquaplanet case** needs the ICON grid file, in a directory you set as
   `icon_grid_dir` in `local.yaml`: see `framework/cases/icon/aquaplanet/README.md`.

6. **Commit** (`git add -A && git commit`); after a fresh clone of your repository,
   `git submodule update --init` fetches `framework/`.

7. **Optional, if you will contribute to this repository:** list in `leak_patterns.txt`
   (in your repository) what must never get into it, one case-insensitive extended
   regular expression per line (your user name, project, paths, case names), and
   install the leak check, which then stops any commit in `framework/` whose files, file
   names or message match:

   ```bash
   framework/tools/install_leak_check.sh
   ```

**Updates of this repository:**

```bash
cd framework && git switch main && git pull
cd .. && git add framework && git commit -m "framework: update"
```

**Changing this repository** (push access, or a fork and a pull request):

```bash
cd framework && git switch main          # the submodule is usually on a detached commit
# edit, test (bash tests/run.sh), commit, push
cd .. && git add framework && git commit -m "framework: <change>"
```

The commit in your repository records which version of the framework your runs used.

### Quick: a clone of this repository only

To try it out: clone this repository, fill in `local.yaml` (and `local_cases.yaml`) in
the clone itself, and run `./run.sh` there; the results go to `runs/` in the clone.
Your changes to the two files then get in the way of `git pull`.

## Running a benchmark

From your repository (or the clone):

```bash
module load JUBE/2.7.1-GCCcore-14.2.0
./run.sh -t <platform> <partition> <benchmark> <case> <strong|weak|storage|long|nproma>
#   e.g. ./run.sh -t sofia zen5_dense icon aquaplanet strong
#   storage: one job size per case, with restart files written, to measure the output
#   and restart size (result columns "Output per subjob", "Restart per subjob")
#   long (CCLM): one run of 24 simulated hours, to compare with the 1-hour runs
#   long (ICON): one run of 48 simulated hours, to compare with the 3-hour runs
#   nproma (ICON): one full dense node with nproma 8, 16, 32 and 48
#   <case>: a test case of the benchmark, listed in cases.yaml (in this repository) or
#   your local_cases.yaml: ... icon aquaplanet strong
./run.sh continue --id <N>     # check the jobs; collects their statistics when they're done
./run.sh result --id <N>       # result table
```

`run.sh` runs `jube` in the framework directory (JUBE resolves the framework's paths
relative to where it starts), with your repository first on `JUBE_INCLUDE_PATH` and
`-o <your repository>/runs`.

Each run gets a directory `runs/<N>/` (not in git) with one workpackage per job
configuration. To look at results in a browser, see [Viewing results](#viewing-results).

## Repository structure

```
main.yaml                  entry point: tags, steps, analysis and result table
platforms/                 one directory per cluster: partitions, Slurm accounts, alignment
                             check per partition, CPU or GPU partitions
  platforms.yaml             available platforms (tags: sofia)
  sofia/platform.yaml
schedulers/
  schedulers.yaml            platform -> scheduler
  slurm/
    scheduler.yaml           Slurm parameters, job script substitution, job_dos, patterns,
                             result columns (walltime, CPU, memory)
    job.slurm.in             job script template
    check_alloc.py           checks that the allocation covers whole CCDs/NUMA domains,
                             writes per-subjob CPU masks, resubmits if misaligned
    subjob.sh                run_subjobs: runs a job's subjobs side by side (sourced by the
                             run scripts); subjob_srun: starts one subjob with its CPU mask
                             (and LD_PRELOAD=$BENCH_PRELOAD, from platform_preload)
    cpu_stats.sh             user/system CPU and CPU efficiency (sacct)
    mem_peak.sh              memory peak vs. limit, OOM kills, file refaults (job cgroup)
    scratch_size.sh          size of the output in the scratch directory, per kind of file
benchmarks/
  benchmarks.yaml            available benchmarks (tags: cclm, icon, lis, nu-wrf)
  cclm/ icon/ lis/ nu-wrf/   per benchmark: benchmark.yaml (how the model is run, for
                             every case), run script
cases.yaml                 test cases in this repository: case tag -> case directory
local_cases.yaml           your own test cases: case tag -> case directory
local.yaml                 your own settings: Slurm accounts, modules of your own builds
cases/<benchmark>/<case>/  a test case: case.yaml (what is run: job sizes, simulated
                             period, input data; extends the benchmark's schedulerset) and
                             template/ (input files and namelist templates)
  icon/aquaplanet/           ICON idealised aquaplanet (NWP physics, R02B06)
viewer/                      live web viewer for the results (see below)
tests/                       tests (bash tests/run.sh)
run.sh                       runs JUBE with your settings and cases (see Setup)
tools/leak_check/            leak check for commits to this repository (git hooks);
tools/install_leak_check.sh    installs it (see Setup, step 7)
runs/                        JUBE output, in a clone of this repository only (ignored by git)
```

### Benchmark or case

- **`benchmark.yaml`: how the model is run**, the same for every case: the run script,
  the I/O helper ranks, what each study tag (`storage`, `long`, `helpers`, ...) changes,
  values derived from the case's (end date, decomposition), patterns and result columns.
- **`case.yaml`: what is run**, everything that belongs to this case: job sizes and time
  limit, the simulated period, the template's own restart interval, the input data.

A case value never hides in a `benchmark.yaml`: the `benchmark.yaml` only names, in the
comment at its top, the values it expects from the case. Where a study tag changes a case
value, the benchmark keeps the rule in a parameter of its own (e.g. `storage` writes one
restart at the end: `lis_restart_interval_run` from the case's `lis_restart_interval`).

What a case sets, per benchmark:

| Benchmark | Settings in `case.yaml` |
|---|---|
| `icon` | `slurm_resources`, `icon_rank_seconds_per_hour` (the time limit is derived from it), `icon_start`, `icon_hours`, `icon_data_dir`, `icon_output_streams`, `icon_latbc` |
| `lis` | `slurm_resources`, `slurm_time`, `lis_start`, `lis_days`, `lis_restart_interval`, `lis_param_dir`, `lis_merra2_dir` |
| `nu-wrf` | `slurm_resources`, `slurm_time`, `nuwrf_start`, `nuwrf_minutes`, `nuwrf_restart_minutes`, `nuwrf_lis_restart_interval`, `nuwrf_param_dir` |
| `cclm` | `slurm_resources`, `slurm_time`, `cclm_ydate_ini`, `cclm_hstart`, `cclm_hstop`, `cclm_nhour_restart`, `cclm_input_dir` |

A value can depend on tags (e.g. `icon_hours` with `long` or `storage`): then all its
variants go in `case.yaml`, none in the `benchmark.yaml`.

### Job sizes

Each `case.yaml` lists the job configurations per `platform+partition+strong|weak`
tag as `slurm_resources`: `;`-separated entries `nodes,tasks,cpus_or_gpus,subjobs`.
`tasks` is the number of MPI tasks per node of one subjob; the third field is CPUs per
task, or GPUs per node on GPU partitions. Weak scaling runs several identical subjobs
side by side in one job (e.g. `1,16,1,24` = 24 subjobs of 16 tasks on one node).
`scheduler.yaml` turns these entries into the Slurm settings; the account and the
alignment check come from the platform (the account: from `local.yaml`), and a benchmark
or case can override them.

## What a job does

`job.slurm` (from `schedulers/slurm/job.slurm.in`):

1. **Allocation check** (`slurm_alloc_align: auto`, set on zen5_dense/zen5_himem):
   the job only continues if its cores, and each subjob's block of cores, form whole
   CCDs or NUMA domains (so 3 subjobs of one CCD always share one whole NUMA domain).
   Otherwise it submits a replacement, keeps its cores until the replacement has
   started (so that it gets other cores), and exits; a node with two misaligned
   attempts is excluded for later replacements, and after 20 attempts the job fails.
   Subjob sizes that can never be aligned on the node type fail at once.
   Where the check is on, the job's cores per node are also **rounded up to whole NUMA
   domains** (48 cores on zen5_dense, 24 on zen5_himem, from `sinfo`'s cores per socket):
   no other job then shares a NUMA domain, and with it the memory bandwidth, with the
   benchmark. The subjobs use only their own cores; the rest
   stays idle. "Cores" in the results counts the used cores, "Allocated cores" the
   reserved (billed) ones; CPU efficiency and memory per core refer to the used cores.
2. **Subjobs** start through `run_subjobs` / `subjob_srun`. Where the alignment check
   is on, each subjob is bound to its own CCD/NUMA-aligned cores; elsewhere Slurm places them. Their output goes to `subjob_<n>.out`/`.err`; `job.err` gets one exit-status
   line per subjob.
3. **Scratch:** output that is not needed afterwards goes to `$BENCH_SCRATCH`
   (`scratch/` in the workpackage, on GPFS), which is deleted when the job ends.
4. **At the end:** the memory peak of the job cgroup is recorded in `job.mem`, the size
   of the output in the scratch directory in `job.scratch` (per subjob and kind of file,
   e.g. `wrf/wrfout_d#_#-#-#_#:#:#`), and the scratch directory is deleted. A job that fails or is stopped early (time limit,
   `scancel`) writes `job.failure`, so JUBE marks it as an error instead of waiting; it
   then stops the benchmark and deletes the scratch directory, and records `job.mem`
   (if Slurm still allows it) and `job.scratch`.

Useful files in a workpackage's `work/` directory: `job.out`, `job.err`,
`subjob_<n>.out/.err`, `job.alloc.log` (allocation history), `job.id` (all attempts).
A replacement attempt overwrites `job.out`, `job.err` and `subjob_<n>.*`; only
`job.alloc.log` keeps the history of all attempts.

## Viewing results

`viewer/` is a small web page that lists all runs, shows their result tables, and
plots time, speedup/throughput and efficiency. You pick the reference row per run,
and several runs can be overlaid. With **merge selected runs**, the selected runs form one
series per benchmark and partition (e.g. core counts added later in a separate run);
rows are then numbered `run:wp`. The server runs on a login node; it only listens
on localhost and needs an access token.

```bash
# on a sofia login node, in your repository
module load JUBE/2.7.1-GCCcore-14.2.0
python3 framework/viewer/serve.py --runs runs   # from your repository; in a clone of
                                                #   this one only: python3 viewer/serve.py
# --port <n> to choose another port (default 8050)
```

It prints two steps for your laptop:

1. an SSH tunnel to **the same login node**, e.g.
   `ssh -N -L 8050:localhost:8050 <vsc-account>@<address of that login node>`
2. a URL with the token, `http://localhost:8050/?token=...`, to open in your browser.

Opening a run or pressing **Refresh** re-analyses it (`jube result -a`), so the page
is always up to date. Plotly is loaded from a CDN, so the browser needs internet access.
Stop the server with Ctrl-C.

## Tests

```bash
bash tests/run.sh
```

Tests `check_alloc.py` (alignment rule, masks, resubmission, failure cases) on fake
node topologies, the job lifecycle of `job.slurm.in` (exit codes, flags, cleanup,
stopping on USR1), `subjob.sh`, `mem_peak.sh`/`cpu_stats.sh`/`scratch_size.sh` against known inputs, the
viewer server (access token, data requests) and the viewer's calculations. They need
no Slurm or JUBE; the viewer test needs Node.js (loaded with `module load nodejs` if
available, skipped otherwise).

## License

BSD 3-Clause, see `LICENSE`. The aquaplanet namelist (`cases/icon/aquaplanet`) is
adapted from ICON's own test experiment, which is under the same license.
