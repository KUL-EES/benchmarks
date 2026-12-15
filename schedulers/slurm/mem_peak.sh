#!/bin/bash
# Peak memory of a Slurm job relative to its memory limit, from the job's cgroup
# (cgroup v2, /sys/fs/cgroup/.../job_<id>) on every node.
#
#   mem_peak.sh
#       Print one line for this node (run once per node, at the end of the job):
#         peak      memory.peak: highest memory use of the whole job on this node,
#                   all steps together, tracked by the kernel. Includes page cache
#                   (e.g. files written to /tmp), which can be reclaimed: writing
#                   enough output alone can take the peak up to 100% of the limit
#                   without any risk of an OOM kill.
#         max       memory.max: the job's memory limit on this node
#         ncpus     the job's CPUs on this node (cpuset.cpus.effective)
#         oom_kill  OOM kills in the job cgroup (memory.events)
#         workingset_refault_file
#                   cached file pages that were evicted and then needed again
#                   (memory.stat). An event counter for the whole job, so unlike
#                   current-state values it survives the end of the subjob steps.
#
#   mem_peak.sh summary FILE [USED_CPUS_PER_NODE]
#       Combine the per-node lines into key=value lines for JUBE (worst node):
#         job_mem_peak           MiB, highest memory.peak
#         job_mem_peak_pct       %, highest memory.peak / memory.max
#         job_mem_peak_per_core  MiB, highest memory.peak / USED_CPUS_PER_NODE (the
#                                cores the subjobs use, when the allocation was
#                                rounded up to whole NUMA domains), or / ncpus
#         job_mem_oom_kills      OOM kills, summed over the nodes
#         job_mem_refault_file   cached file pages that were evicted and needed
#                                again, summed: the page cache was too small,
#                                causing extra I/O
# Jobs on sofia cannot swap (memory.swap.max = 0), so OOM kills are the only sign
# of a real memory shortage. Page fault and reclaim counters are not reported: on
# sofia they are dominated by page cache recycling and huge pages.

node() {
    local cg ncpus
    cg=/sys/fs/cgroup$(sed -n 's|^0::||p' /proc/self/cgroup | grep -oE '^.*/job_[0-9]+') ||
        { echo "mem_peak.sh: no job cgroup in /proc/self/cgroup" >&2; return 1; }
    ncpus=$(tr ',' '\n' < "$cg/cpuset.cpus.effective" |
        awk -F- 'NF { n += ($2 == "" ? 1 : $2 - $1 + 1) } END { print n + 0 }')
    printf 'host=%s peak=%s max=%s ncpus=%s oom_kill=%s %s\n' "$(hostname -s)" \
        "$(<"$cg/memory.peak")" "$(<"$cg/memory.max")" "$ncpus" \
        "$(awk '$1 == "oom_kill" { print $2 }' "$cg/memory.events")" \
        "$(awk '$1 == "workingset_refault_file" { printf "%s=%s ", $1, $2 }' "$cg/memory.stat")"
}

summary() {
    [[ -s "$1" ]] || return 0
    awk -v used="${2:-}" '
        {
            split("", v)  # forget the values of the previous node
            for (i = 1; i <= NF; i++) { split($i, kv, "="); v[kv[1]] = kv[2] }
            mib = 1024 * 1024
            if (v["peak"] / mib > peak) peak = v["peak"] / mib
            if (v["max"] ~ /^[0-9]+$/ && 100 * v["peak"] / v["max"] > pct) pct = 100 * v["peak"] / v["max"]
            ncpus = used > 0 ? used : v["ncpus"]
            if (ncpus > 0 && v["peak"] / ncpus / mib > per_core) per_core = v["peak"] / ncpus / mib
            oom += v["oom_kill"]
            refault_file += v["workingset_refault_file"]
        }
        END {
            printf "job_mem_peak=%.1f\njob_mem_peak_pct=%.1f\n", peak, pct
            printf "job_mem_peak_per_core=%.1f\njob_mem_oom_kills=%d\n", per_core, oom
            printf "job_mem_refault_file=%d\n", refault_file
        }' "$1"
}

case "${1:-}" in
    "") node ;;
    summary) summary "${2:?FILE}" "${3:-}" ;;
    *) echo "usage: $0 | $0 summary FILE [USED_CPUS_PER_NODE]" >&2; exit 2 ;;
esac
