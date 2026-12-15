#!/bin/bash
# CPU accounting of a Slurm job from sacct: the line of the job itself (no step
# suffix) holds the sum over all steps. (With -X its CPU fields are zero.)
#
#   cpu_stats.sh JOBID [USED_CPUS]
#       job_cpu_user        s, user CPU time
#       job_cpu_system      s, system CPU time
#       job_cpu_system_pct  %, system time / total CPU time
#       job_cpu_efficiency  %, total CPU time / (elapsed time x CPUs), where CPUs are
#                           USED_CPUS if given (the cores the subjobs use, when the
#                           allocation was rounded up to whole NUMA domains), else
#                           all allocated CPUs
#
# The efficiency counts every allocated CPU for the whole job, including setup
# before and after the subjobs. MPI ranks that wait for messages usually spin and
# count as busy user time, so a high efficiency does not mean a balanced load.
# (AveCPUFreq is not reported: on sofia it gives implausible values.)

sacct -j "${1:?JOBID}" -n -P -o JobID,TotalCPU,UserCPU,SystemCPU,CPUTimeRAW,AllocCPUS |
    awk -F'|' -v used="${2:-}" '
    # [D-]HH:MM:SS[.mmm] or MM:SS[.mmm] -> seconds
    function sec(t,   d, n, p) {
        d = 0
        if (t ~ /-/) { split(t, p, "-"); d = p[1]; t = p[2] }
        n = split(t, p, ":")
        return d * 86400 + (n == 3 ? p[1] * 3600 + p[2] * 60 + p[3] : p[1] * 60 + p[2])
    }
    $1 !~ /\./ {
        total = sec($2); user = sec($3); sys = sec($4)
        printf "job_cpu_user=%.1f\njob_cpu_system=%.1f\n", user, sys
        if (total > 0) printf "job_cpu_system_pct=%.2f\n", 100 * sys / total
        # CPUTimeRAW = elapsed x allocated CPUs; scaled to the used CPUs if given
        cputime = $5
        if (used > 0 && $6 > 0) cputime = $5 * used / $6
        if (cputime > 0) printf "job_cpu_efficiency=%.1f\n", 100 * total / cputime
    }'
