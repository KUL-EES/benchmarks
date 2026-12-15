# benchmarks

Strong- and weak-scaling benchmarks of the regional climate and land-surface
models CCLM, ICON, LIS and NU-WRF on VSC clusters, run with
[JUBE](https://apps.fz-juelich.de/jsc/jube/docu/index.html) on Slurm.

This repository has one test case, an idealised ICON aquaplanet
(`cases/icon/aquaplanet`); for the other models, bring your own cases (see
[Setup](#setup)).

## Setup

1. **Your Slurm accounts:** fill in `platform_account` per partition in `local.yaml`.
2. **Your own model builds** (LIS, NU-WRF, CCLM; ICON is installed centrally): their
   module directory and module name, also in `local.yaml`.
3. **Your own test cases:** a case is a directory with a `case.yaml` (the case's
   parameters, e.g. start date, input data directory, job sizes, which extend the
   benchmark's) and a `template/` directory (input files, namelist templates); see
   `cases/icon/aquaplanet`. List them in `local_cases.yaml` (tag -> directory).
4. **The aquaplanet case** needs the ICON grid file: see `cases/icon/aquaplanet/README.md`.

To keep `local.yaml` and `local_cases.yaml` out of the way of updates of this repository,
you can keep your own copies in a directory of your own and put it on JUBE's include
path, where they are found first: `export JUBE_INCLUDE_PATH=/path/to/my-settings`.

## Running a benchmark

```bash
module load JUBE/2.7.1-GCCcore-14.2.0
jube run main.yaml -t <platform> <partition> <benchmark> <case> <strong|weak|storage|long|nproma>
#   e.g. jube run main.yaml -t sofia zen5_dense icon aquaplanet strong
#   storage: one job size per case, with restart files written, to measure the output
#   and restart size (result columns "Output per subjob", "Restart per subjob")
#   long (CCLM): one run of 24 simulated hours, to compare with the 1-hour runs
#   long (ICON): one run of 48 simulated hours, to compare with the 3-hour runs
#   nproma (ICON): one full dense node with nproma 8, 16, 32 and 48
#   <case>: a test case of the benchmark, listed in cases.yaml (in this repository) or
#   local_cases.yaml (your own cases): ... icon aquaplanet strong
jube continue runs --id <N>    # check the jobs; collects their statistics when they're done
jube result runs --id <N>      # result table
```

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
  cclm/ icon/ lis/ nu-wrf/   per benchmark: benchmark.yaml (resources per tag, parameters,
                             patterns, result columns), run script
cases.yaml                 test cases in this repository: case tag -> case directory
local_cases.yaml           your own test cases: case tag -> case directory
local.yaml                 your own settings: Slurm accounts, modules of your own builds
cases/<benchmark>/<case>/  a test case: case.yaml (the case's parameters, e.g. start date,
                             input data directory, job sizes; they extend the benchmark's
                             schedulerset) and template/ (input files and namelist templates)
  icon/aquaplanet/           ICON idealised aquaplanet (NWP physics, R02B06)
viewer/                      live web viewer for the results (see below)
tests/                       tests (bash tests/run.sh)
runs/                        JUBE output (ignored by git)
```

### Resources per benchmark

Each `benchmark.yaml` lists the job configurations per `platform+partition+strong|weak`
tag as `slurm_resources`: `;`-separated entries `nodes,tasks,cpus_or_gpus,subjobs`.
`tasks` is the number of MPI tasks per node of one subjob; the third field is CPUs per
task, or GPUs per node on GPU partitions. Weak scaling runs several identical subjobs
side by side in one job (e.g. `1,16,1,24` = 24 subjobs of 16 tasks on one node).
`scheduler.yaml` turns these entries into the Slurm settings; the account and the
alignment check come from the platform (the account: from `local.yaml`), and a benchmark
or case can override them. A case's `case.yaml` can set its own `slurm_resources`.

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
# on a sofia login node, in this directory
module load JUBE/2.7.1-GCCcore-14.2.0
python3 viewer/serve.py            # --port <n> to choose another port (default 8050)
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
