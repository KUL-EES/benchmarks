#!/bin/bash
# Runs MPI rank 0 of a LIS subjob under diagnostic tools; all other ranks run the
# command unchanged. Started by srun for every rank (see lis.run.sh.in), in the
# subjob's directory runs/<subjob>, where the tools write their output.
#
#   lis_rank0.sh <tools> <command> [args...]
#
# <tools>: comma-separated list (empty: no tool, the command runs unchanged):
#   time    /usr/bin/time -v -> rank0.time: wall, user and system CPU time, page
#           faults, voluntary/involuntary context switches (of the whole process,
#           including strace if that is used too)
#   strace  strace -f -w -c -> rank0.strace: wall time per kind of system call
#           (adds overhead to every system call of rank 0)
#   gperf   gperftools CPU profiler (sampling, CPU time only) -> rank0.prof; read it
#           with: module load gperftools/2.16-GCCcore-14.2.0
#                 pprof --text $(which LIS) rank0.prof | head -40
#           (GPERF_LIB: the profiler library, default the sofia gperftools module)
set -u
tools="${1:?usage: lis_rank0.sh <tools> <command> [args...]}"
shift
if [[ "${SLURM_PROCID:?not started by srun}" != 0 || "$tools" == none ]]; then
    exec "$@"
fi

cmd=("$@")
IFS=, read -ra list <<< "$tools"
# innermost first: the profiler applies to the command itself, strace wraps it,
# time wraps everything
for t in "${list[@]}"; do
    if [[ "$t" == gperf ]]; then
        lib="${GPERF_LIB:-/apps/sofia/RL9/zen5-ib/software/gperftools/2.16-GCCcore-14.2.0/lib/libprofiler.so}"
        [[ -f "$lib" ]] || { echo "lis_rank0.sh: $lib does not exist" >&2; exit 1; }
        cmd=(env LD_PRELOAD="${LD_PRELOAD:+$LD_PRELOAD:}$lib" CPUPROFILE="$PWD/rank0.prof" \
             CPUPROFILE_FREQUENCY="${CPUPROFILE_FREQUENCY:-250}" "${cmd[@]}")
    fi
done
for t in "${list[@]}"; do
    [[ "$t" == strace ]] && cmd=(strace -f -w -c -o "$PWD/rank0.strace" "${cmd[@]}")
done
for t in "${list[@]}"; do
    [[ "$t" == time ]] && cmd=(/usr/bin/time -v -o "$PWD/rank0.time" "${cmd[@]}")
done
for t in "${list[@]}"; do
    case "$t" in
        time|strace|gperf) ;;
        *) echo "lis_rank0.sh: unknown tool '$t' (time, strace, gperf)" >&2; exit 1 ;;
    esac
done
echo "lis_rank0.sh: rank 0 runs: ${cmd[*]}" >&2
exec "${cmd[@]}"
