# Source this file from a benchmark run script.
#
# run_subjobs NSUBJOBS NTASKS_PER_NODE SETUP -- cmd [args...]
#
# Runs all subjobs of a job side by side and waits for them. For each subjob
# ISUBJOB (01, 02, ... as `seq -w`), in its own subshell: calls the run script's
# function `SETUP ISUBJOB` (prepare the subjob's input, cd into its directory),
# then `subjob_srun ISUBJOB NTASKS_PER_NODE -- cmd`. Returns 1 if any subjob, or
# its setup, failed.
#
# subjob_srun ISUBJOB NTASKS_PER_NODE -- cmd [args...]
#
# If check_alloc.py wrote $SLURM_SUBMIT_DIR/alloc/subjob_<ISUBJOB>.cpubind, the
# subjob is bound explicitly to its CCD/NUMA-aligned cores with mask_cpu. The
# step gets no -c/--exact (-c implies --exact, which would restrict the step to
# cores picked by Slurm) and --overlap, so that concurrent subjob steps can each
# bind to their own part of the job allocation.
# Without that file (alignment disabled), fall back to Slurm's own placement.
#
# Preload: if BENCH_PRELOAD is set (scheduler.yaml), the subjob's command runs with
# LD_PRELOAD=$BENCH_PRELOAD (added before an LD_PRELOAD already set), only in the
# processes srun starts. Each library must exist, otherwise the subjob fails
# before srun.
#
# End of the step: srun --wait=SUBJOB_SRUN_WAIT (default 300 s) ends the remaining
# tasks that long after the first task has exited. Without it, a rank that stops on
# its own (e.g. Fortran `stop`, exit code 0) leaves the others waiting in MPI, at
# full CPU, until the job's time limit. Normally all ranks end within seconds.
#
# Output: concurrent subjobs would otherwise interleave in job.out/job.err. The
# stdout and stderr of each subjob's srun (task output, srun's own messages such
# as cpu-bind lines, OOM kills and launch errors) go to
# $SLURM_SUBMIT_DIR/subjob_<ISUBJOB>.out and .err. One summary line with the
# exit status is written to the job's stderr (job.err).
subjob_srun() {
    local isubjob="$1" ntasks_per_node="$2"
    shift 2
    [[ "$1" == "--" ]] && shift
    local dir="${SLURM_SUBMIT_DIR:-.}"
    local bindfile="$dir/alloc/subjob_${isubjob}.cpubind"
    local out="$dir/subjob_${isubjob}.out" err="$dir/subjob_${isubjob}.err"
    local rc lib wait="${SUBJOB_SRUN_WAIT:-300}"
    if [[ -n "${BENCH_PRELOAD:-}" ]]; then
        for lib in ${BENCH_PRELOAD//:/ }; do
            [[ -f "$lib" ]] || { echo "subjob ${isubjob}: preload library $lib (BENCH_PRELOAD) does not exist" >&2; return 1; }
        done
        set -- env LD_PRELOAD="${BENCH_PRELOAD}${LD_PRELOAD:+:$LD_PRELOAD}" "$@"
    fi
    if [[ -f "$bindfile" ]]; then
        # no CPUs-per-task setting may reach this srun: sbatch --cpus-per-task also
        # sets SLURM_TRES_PER_TASK=cpu=N, which srun reads as -c (and thus --exact)
        env -u SRUN_CPUS_PER_TASK -u SLURM_CPUS_PER_TASK -u SLURM_TRES_PER_TASK \
            "${MPIRUN:-srun}" --overlap --nodes="$SLURM_JOB_NUM_NODES" --ntasks-per-node="$ntasks_per_node" \
            --cpu-bind="verbose,$(<"$bindfile")" --mem-bind=local --wait="$wait" "$@" >"$out" 2>"$err"
    else
        # block:block: consecutive ranks on consecutive cores, as with the masks above
        # (Slurm's default block:cyclic would alternate ranks between NUMA domains)
        "${MPIRUN:-srun}" --exact --distribution=block:block --nodes="$SLURM_JOB_NUM_NODES" --ntasks-per-node="$ntasks_per_node" \
            --cpus-per-task="${SLURM_CPUS_PER_TASK:-1}" --cpu-bind=verbose,cores --mem-bind=local --wait="$wait" "$@" >"$out" 2>"$err"
    fi
    rc=$?
    echo "subjob ${isubjob}: exit status ${rc} (see subjob_${isubjob}.out, subjob_${isubjob}.err)" >&2
    return "$rc"
}

run_subjobs() {
    local nsubjobs="$1" ntasks_per_node="$2" setup="$3"
    shift 3
    [[ "$1" == "--" ]] && shift
    local isubjob pid status=0
    local -a pids=()
    for isubjob in $(seq -w 1 "$nsubjobs"); do
        (
            "$setup" "$isubjob" || { echo "subjob ${isubjob}: setup failed" >&2; exit 1; }
            subjob_srun "$isubjob" "$ntasks_per_node" -- "$@"
        ) &
        pids+=("$!")
    done
    for pid in "${pids[@]}"; do
        wait "$pid" || status=1
    done
    return "$status"
}
