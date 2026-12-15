#!/bin/bash
# Size of the output that the benchmark wrote to its scratch directory
# ($BENCH_SCRATCH/<subjob>/...), measured at the end of the job, just before the
# scratch directory is deleted. Apparent file sizes (the bytes in the files, as
# `du --apparent-size`), not the blocks GPFS allocates for them.
#
#   scratch_size.sh record DIR
#       Print one line per subjob and kind of file. The kind is the file's path
#       within the subjob directory with every run of digits replaced by '#', so
#       that the files of one output stream (e.g. wrfout_d01_<date>) form one kind:
#         subjob=1 files=7 bytes=123456 restart=0 kind=wrf/wrfout_d#_#-#-#_#:#:#
#       restart=1 if the kind contains "rst" or "restart" (any case). The kind comes
#       last, so it may contain spaces. Files directly in DIR count as subjob "-".
#       Always prints a first comment line, so an empty scratch directory still
#       gives a (zero) result.
#
#   scratch_size.sh summary FILE
#       Combine the lines into key=value lines for JUBE (per subjob: the mean over
#       the subjobs, which run the same case):
#         job_scratch_mib       MiB per subjob, all files
#         job_scratch_rst_mib   MiB per subjob, restart files only
#         job_scratch_files     number of files per subjob
#       Nothing if FILE does not exist (e.g. the job stopped before the benchmark).

record() {
    local dir="$1"
    echo "# scratch_size.sh: $dir"
    [[ -d "$dir" ]] || return 0
    find "$dir" -type f -printf '%s %P\n' | awk '
        {
            bytes = $1
            path = substr($0, length($1) + 2)
            n = index(path, "/")
            if (n > 0) { subjob = substr(path, 1, n - 1); rel = substr(path, n + 1) }
            else       { subjob = "-"; rel = path }
            kind = rel
            gsub(/[0-9]+/, "#", kind)
            key = subjob SUBSEP kind
            files[key]++
            size[key] += bytes
        }
        END {
            for (key in files) {
                split(key, k, SUBSEP)
                rst = (tolower(k[2]) ~ /rst|restart/) ? 1 : 0
                printf "subjob=%s files=%d bytes=%.0f restart=%d kind=%s\n", k[1], files[key], size[key], rst, k[2]
            }
        }' | LC_ALL=C sort
}

summary() {
    [[ -f "$1" ]] || return 0
    awk '
        /^#/ { next }
        {
            for (i = 1; i <= 4; i++) { split($i, kv, "="); v[kv[1]] = kv[2] }
            subjobs[v["subjob"]] = 1
            files += v["files"]
            bytes += v["bytes"]
            if (v["restart"] == 1) rst += v["bytes"]
        }
        END {
            n = 0
            for (s in subjobs) n++
            if (n == 0) n = 1
            mib = 1024 * 1024
            printf "job_scratch_mib=%.1f\njob_scratch_rst_mib=%.1f\njob_scratch_files=%.1f\n", bytes / n / mib, rst / n / mib, files / n
        }' "$1"
}

case "${1:-}" in
    record) record "${2:?DIR}" ;;
    summary) summary "${2:?FILE}" ;;
    *) echo "usage: $0 record DIR | $0 summary FILE" >&2; exit 2 ;;
esac
