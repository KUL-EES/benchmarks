#!/bin/bash
# Tests for the job lifecycle in schedulers/slurm/job.slurm.in, without Slurm or JUBE:
# the template is filled in with fixed values and run with a fake srun, a stand-in
# check_alloc.py and a stand-in benchmark script (run.sh).
#     bash tests/test_job_lifecycle.sh
SLURM_DIR=$(cd "$(dirname "$0")/../schedulers/slurm" && pwd)
TMP=$(mktemp -d)
trap 'pkill -f "lifecycle_marker_$$" 2>/dev/null; rm -rf "$TMP"' EXIT
fails=0
MARK="lifecycle_marker_$$"   # in the command line of every process the benchmark starts

expect() {  # name, expected, actual
    if [[ "$2" == "$3" ]]; then echo "ok   $1"; else echo "FAIL $1: got '$3', want '$2'"; fails=$((fails + 1)); fi
}

# job.slurm with fixed values for the JUBE placeholders
sed -e 's/^#SLURM_[A-Z_]*_CONFIG#$/#/' -e 's/^#ENV#$//' -e 's/#ALLOC_CHECK_ARGS#/--align=auto/' \
    -e 's/^#PREPROCESS#$//' -e 's/^#POSTPROCESS#$//' -e 's/#MEASUREMENT# #STARTER# #ARGS_STARTER# #EXECUTABLE# #ARGS_EXECUTABLE#/bash run.sh/' \
    -e 's/#FLAG_SUCCESS#/touch job.success/' -e 's/#FLAG_FAILURE#/touch job.failure/' \
    "$SLURM_DIR/job.slurm.in" > "$TMP/job.slurm"
if grep -q '#[A-Z_]*#' <(grep -v '^#SBATCH' "$TMP/job.slurm"); then
    echo "FAIL unfilled placeholders: $(grep -o '#[A-Z_]*#' "$TMP/job.slurm" | grep -v SBATCH | sort -u | tr '\n' ' ')"; fails=$((fails + 1))
fi

# fake srun: only the end-of-job memory read; records whether job.success already existed
mkdir -p "$TMP/bin"
cat > "$TMP/bin/srun" <<'EOF'
#!/bin/bash
[ -e job.success ] && echo "srun after job.success" >> order.txt
echo "host=fake peak=1 max=2 ncpus=1 oom_kill=0 workingset_refault_file=0"
EOF
chmod +x "$TMP/bin/srun"

run_job() {  # case name, check_alloc.py body, run.sh body -> runs job.slurm in $TMP/<case>
    local d="$TMP/$1"
    mkdir -p "$d" && cd "$d" || exit 1
    cp "$TMP/job.slurm" . && cp "$SLURM_DIR/scratch_size.sh" .
    printf '%s\n' "$2" > check_alloc.py
    printf '%s\n' "$3" > run.sh
    PATH="$TMP/bin:$PATH" SLURM_SUBMIT_DIR="$d" SLURM_JOB_ID=1 SLURM_JOB_NUM_NODES=1 \
        bash job.slurm > job.out 2> job.err
}
state() {  # "<exit> <files> scratch:<yes|no>" for the case directory
    echo "$1 $(ls job.success job.failure job.mem job.scratch 2>/dev/null | tr '\n' ' ')scratch:$([ -e scratch ] && echo yes || echo no)"
}
OK='import sys; sys.exit(0)'
WRITE='mkdir -p "$BENCH_SCRATCH/1"; echo data > "$BENCH_SCRATCH/1/out"'

run_job success "$OK" "$WRITE"
expect "success: flag, job.mem, job.scratch, scratch deleted" "0 job.mem job.scratch job.success scratch:no" "$(state $?)"
expect "success: job.mem recorded before job.success" "" "$(cat order.txt 2>/dev/null)"
expect "success: job.scratch has the output size before deletion" "subjob=1 files=1 bytes=5 restart=0 kind=out" "$(grep -v '^#' job.scratch)"

run_job resubmitted 'import sys; sys.exit(3)' "$WRITE"
expect "check_alloc exit 3 (resubmitted): stop quietly, nothing written" "0 scratch:no" "$(state $?)"

run_job check_fail 'import sys; sys.exit(1)' "$WRITE"
expect "check_alloc exit 1 (failure): job.failure" "1 job.failure scratch:no" "$(state $?)"

run_job check_syntax 'def broken(:' "$WRITE"
expect "check_alloc cannot run (syntax error): job.failure" "1 job.failure scratch:no" "$(state $?)"

run_job check_args 'import sys; sys.exit(2)' "$WRITE"
expect "check_alloc exit 2 (bad arguments): job.failure" "1 job.failure scratch:no" "$(state $?)"

run_job bench_fail "$OK" "$WRITE; exit 5"
expect "benchmark fails: job.failure, job.mem, job.scratch, scratch deleted" "5 job.failure job.mem job.scratch scratch:no" "$(state $?)"
expect "benchmark fails: job.scratch has the output size" "subjob=1 files=1 bytes=5 restart=0 kind=out" "$(grep -v '^#' job.scratch)"

# USR1 (time limit) while the benchmark runs, with a child process of its own
d="$TMP/usr1"; mkdir -p "$d" && cd "$d" || exit 1
cp "$TMP/job.slurm" "$SLURM_DIR/scratch_size.sh" .; printf '%s\n' "$OK" > check_alloc.py
printf '%s\n' "$WRITE" "bash -c 'sleep 300; :' $MARK & bash -c 'sleep 300; :' $MARK; wait" > run.sh
PATH="$TMP/bin:$PATH" SLURM_SUBMIT_DIR="$d" SLURM_JOB_ID=1 SLURM_JOB_NUM_NODES=1 \
    bash job.slurm > job.out 2> job.err &
pid=$!
sleep 1
expect "USR1: benchmark running before the signal" "2" "$(pgrep -fc "$MARK")"
start=$SECONDS; kill -USR1 $pid; wait $pid; rc=$?
expect "USR1: job.failure, job.mem, job.scratch, scratch deleted" "1 job.failure job.mem job.scratch scratch:no" "$(state $rc)"
expect "USR1: benchmark processes stopped" "0" "$(pgrep -fc "$MARK")"
expect "USR1: stopped within a few seconds" "yes" "$( (( SECONDS - start < 10 )) && echo yes || echo no)"

# outside Slurm (no SLURM_SUBMIT_DIR): stop before touching any scratch directory
d="$TMP/nosubmitdir"; mkdir -p "$d" && cd "$d" || exit 1
cp "$TMP/job.slurm" .; printf '%s\n' "$OK" > check_alloc.py; printf '%s\n' "$WRITE" > run.sh
env -u SLURM_SUBMIT_DIR PATH="$TMP/bin:$PATH" bash job.slurm > job.out 2> job.err
rc=$?
expect "no SLURM_SUBMIT_DIR: stops with an error" "yes" "$( [[ $rc -ne 0 ]] && grep -q SLURM_SUBMIT_DIR job.err && echo yes || echo no)"

exit $((fails > 0))
