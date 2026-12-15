#!/bin/bash
# Tests for schedulers/slurm/mem_peak.sh (summary) and cpu_stats.sh (with a fake sacct).
#     bash tests/test_stats.sh
SLURM_DIR=$(cd "$(dirname "$0")/../schedulers/slurm" && pwd)
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT
fails=0

expect() {  # name, expected output, actual output
    if [[ "$2" == "$3" ]]; then
        echo "ok   $1"
    else
        echo "FAIL $1"; diff <(echo "$2") <(echo "$3") | sed 's/^/     /'; fails=$((fails + 1))
    fi
}

# ---------------------------------------------------------------- mem_peak.sh summary
cat > "$TMP/job.mem" <<'EOF'
host=hc001 peak=4294967296 max=7969177600 ncpus=4 oom_kill=0 workingset_refault_file=120
host=hc002 peak=6442450944 max=7969177600 ncpus=4 oom_kill=1 workingset_refault_file=30
EOF
expect "mem_peak summary: worst node, OOM kills and refaults summed" "job_mem_peak=6144.0
job_mem_peak_pct=80.8
job_mem_peak_per_core=1536.0
job_mem_oom_kills=1
job_mem_refault_file=150" "$(bash "$SLURM_DIR/mem_peak.sh" summary "$TMP/job.mem")"

expect "mem_peak summary: per core over the used cores (rounded-up allocation)" "job_mem_peak_per_core=3072.0" \
    "$(bash "$SLURM_DIR/mem_peak.sh" summary "$TMP/job.mem" 2 | grep per_core)"

: > "$TMP/empty.mem"
expect "mem_peak summary: empty file gives nothing" "" "$(bash "$SLURM_DIR/mem_peak.sh" summary "$TMP/empty.mem")"
expect "mem_peak summary: missing file gives nothing" "" "$(bash "$SLURM_DIR/mem_peak.sh" summary "$TMP/nope")"

# ---------------------------------------------------------------- scratch_size.sh
S="$TMP/scratch"
mkdir -p "$S/1/wrf" "$S/2/wrf" "$S/1/lis/SURFACEMODEL/201507"
printf '%100s' '' > "$S/1/wrf/wrfout_d01_2015-07-31_00:00:00"
printf '%100s' '' > "$S/1/wrf/wrfout_d01_2015-07-31_01:00:00"
printf '%300s' '' > "$S/1/wrf/wrfrst_d01_2015-07-31_06:00:00"
printf '%50s'  '' > "$S/1/lis/SURFACEMODEL/201507/LIS_HIST_201507310100.d01.nc"
printf '%100s' '' > "$S/2/wrf/wrfout_d01_2015-07-31_00:00:00"
ln -s "$S/1/wrf/wrfrst_d01_2015-07-31_06:00:00" "$S/2/link_not_counted"
bash "$SLURM_DIR/scratch_size.sh" record "$S" > "$TMP/job.scratch"
expect "scratch_size record: per subjob and kind (digits as #), restart flag, no symlinks" "# scratch_size.sh: $S
subjob=1 files=1 bytes=300 restart=1 kind=wrf/wrfrst_d#_#-#-#_#:#:#
subjob=1 files=1 bytes=50 restart=0 kind=lis/SURFACEMODEL/#/LIS_HIST_#.d#.nc
subjob=1 files=2 bytes=200 restart=0 kind=wrf/wrfout_d#_#-#-#_#:#:#
subjob=2 files=1 bytes=100 restart=0 kind=wrf/wrfout_d#_#-#-#_#:#:#" "$(cat "$TMP/job.scratch")"

# 2 subjobs: 650 bytes, 300 of them restart, 5 files -> per subjob 325, 150, 2.5
printf 'subjob=1 files=4 bytes=%d restart=0 kind=a
subjob=1 files=0 bytes=%d restart=1 kind=b rst
subjob=2 files=1 bytes=%d restart=0 kind=a
' \
    $((350 * 1048576)) $((300 * 1048576)) 0 > "$TMP/sizes.scratch"
expect "scratch_size summary: mean per subjob, restart separately" "job_scratch_mib=325.0
job_scratch_rst_mib=150.0
job_scratch_files=2.5" "$(bash "$SLURM_DIR/scratch_size.sh" summary "$TMP/sizes.scratch")"

bash "$SLURM_DIR/scratch_size.sh" record "$TMP/no_such_dir" > "$TMP/none.scratch"
expect "scratch_size summary: no scratch directory gives zeros" "job_scratch_mib=0.0
job_scratch_rst_mib=0.0
job_scratch_files=0.0" "$(bash "$SLURM_DIR/scratch_size.sh" summary "$TMP/none.scratch")"
expect "scratch_size summary: missing file gives nothing" "" "$(bash "$SLURM_DIR/scratch_size.sh" summary "$TMP/nope")"

# ---------------------------------------------------------------- cpu_stats.sh
# fake sacct: prints $TMP/sacct.out (the format of `sacct -n -P -o JobID,TotalCPU,...`)
mkdir -p "$TMP/bin"
printf '#!/bin/bash\ncat "%s/sacct.out"\n' "$TMP" > "$TMP/bin/sacct"
chmod +x "$TMP/bin/sacct"
cpu_stats() { PATH="$TMP/bin:$PATH" bash "$SLURM_DIR/cpu_stats.sh" 1 "$@"; }

# real output of a CCLM job on sofia (job 1693670): job line + steps
cat > "$TMP/sacct.out" <<'EOF'
1693670|02:52:24|02:51:52|00:32.332|10576
1693670.batch|00:00.426|00:00.279|00:00.147|10576
1693670.extern|00:00:00|00:00:00|00:00:00|10584
1693670.0|01:27:29|01:27:10|00:19.050|5280
1693670.1|01:24:55|01:24:42|00:13.135|5120
EOF
expect "cpu_stats: job line only, MM:SS.mmm and HH:MM:SS" "job_cpu_user=10312.0
job_cpu_system=32.3
job_cpu_system_pct=0.31
job_cpu_efficiency=97.8" "$(cpu_stats)"

echo '7|1-02:00:00|1-01:59:00|01:00.000|200000' > "$TMP/sacct.out"
expect "cpu_stats: D-HH:MM:SS" "job_cpu_user=93540.0
job_cpu_system=60.0
job_cpu_system_pct=0.06
job_cpu_efficiency=46.8" "$(cpu_stats)"

# rounded-up allocation: 48 CPUs allocated (AllocCPUS), 16 used; CPUTimeRAW = 100 s x 48
echo '8|00:26:40|00:26:00|00:40.000|4800|48' > "$TMP/sacct.out"
expect "cpu_stats: efficiency over all allocated CPUs without USED_CPUS" "job_cpu_efficiency=33.3" "$(cpu_stats | grep efficiency)"
expect "cpu_stats: efficiency over the used CPUs" "job_cpu_efficiency=100.0" "$(cpu_stats 16 | grep efficiency)"

: > "$TMP/sacct.out"
expect "cpu_stats: unknown job gives nothing" "" "$(cpu_stats)"

exit $((fails > 0))
