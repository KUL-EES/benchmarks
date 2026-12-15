#!/bin/bash
# Tests for schedulers/slurm/subjob.sh (run_subjobs, subjob_srun) with a fake srun.
#     bash tests/test_subjob.sh
SLURM_DIR=$(cd "$(dirname "$0")/../schedulers/slurm" && pwd)
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT
fails=0
expect() {  # name, expected, actual
    if [[ "$2" == "$3" ]]; then echo "ok   $1"; else echo "FAIL $1: got '$3', want '$2'"; fails=$((fails + 1)); fi
}

# fake srun: prints its arguments and working directory; fails in directory "$FAIL_IN"
cat > "$TMP/srun" <<'EOF'
#!/bin/bash
echo "dir=$(basename "$PWD") args=$*"
echo "env: cpus=${SLURM_CPUS_PER_TASK:-unset} srun_cpus=${SRUN_CPUS_PER_TASK:-unset} tres=${SLURM_TRES_PER_TASK:-unset}"
echo "stderr line" >&2
[[ "$(basename "$PWD")" == "${FAIL_IN:-none}" ]] && exit 7
exit 0
EOF
chmod +x "$TMP/srun"
# as in a job submitted with --cpus-per-task=1 (sbatch sets both variables)
unset BENCH_PRELOAD LD_PRELOAD SUBJOB_SRUN_WAIT
export MPIRUN="$TMP/srun" SLURM_SUBMIT_DIR="$TMP" SLURM_JOB_NUM_NODES=1 SLURM_CPUS_PER_TASK=1 SLURM_TRES_PER_TASK=cpu=1
source "$SLURM_DIR/subjob.sh"
setup() { mkdir -p "$TMP/runs/$1" && cd "$TMP/runs/$1"; }   # what a run script's setup does
cd "$TMP" || exit 1

# 1. three subjobs, fallback placement (no mask files)
run_subjobs 3 4 setup -- app --flag 2> err.txt
expect "all succeed: exit 0" "0" "$?"
expect "one output file per subjob" "subjob_1.out subjob_2.out subjob_3.out" "$(ls subjob_*.out | tr '\n' ' ' | sed 's/ $//')"
expect "each subjob runs in its own directory" "dir=2" "$(head -1 subjob_2.out | cut -d' ' -f1)"
expect "fallback: --exact, block:block and --cpu-bind=cores" "yes" "$(grep -q -- '--exact --distribution=block:block .*--cpu-bind=verbose,cores .* app --flag' subjob_1.out && echo yes || echo no)"
expect "srun's stderr in subjob_<n>.err" "stderr line" "$(cat subjob_3.err)"
expect "one exit line per subjob in the job's stderr" "3" "$(grep -c 'exit status 0' err.txt)"

# 2. one subjob fails
rm -f subjob_*
FAIL_IN=2 run_subjobs 3 4 setup -- app 2> err.txt
expect "one subjob fails: exit 1" "1" "$?"
expect "its exit status is reported" "yes" "$(grep -q 'subjob 2: exit status 7' err.txt && echo yes || echo no)"
expect "the others still ran" "2" "$(cat subjob_1.out subjob_3.out | grep -c '^dir=')"

# 3. the setup of one subjob fails
rm -f subjob_*
bad_setup() { [[ "$1" != 2 ]] && setup "$1"; }
run_subjobs 3 4 bad_setup -- app 2> err.txt
expect "setup fails: exit 1 and reported" "1 yes" "$? $(grep -q 'subjob 2: setup failed' err.txt && echo yes || echo no)"
expect "no srun for that subjob" "no" "$([ -e subjob_2.out ] && echo yes || echo no)"

# 4. with mask files from check_alloc.py: --overlap and the mask, no -c / --exact
rm -f subjob_*
mkdir -p alloc && echo "mask_cpu:0x1,0x2" > alloc/subjob_1.cpubind
run_subjobs 1 2 setup -- app 2> err.txt
args=$(head -1 subjob_1.out)
expect "mask: --overlap and mask_cpu" "yes" "$([[ $args == *--overlap* && $args == *mask_cpu:0x1,0x2* ]] && echo yes || echo no)"
expect "mask: no --exact or --cpus-per-task" "no" "$([[ $args == *--exact* || $args == *--cpus-per-task* ]] && echo yes || echo no)"
expect "mask: no CPUs-per-task variable reaches srun (incl. SLURM_TRES_PER_TASK)" \
    "env: cpus=unset srun_cpus=unset tres=unset" "$(sed -n 2p subjob_1.out)"

# 5. names with 10 or more subjobs match seq -w (and check_alloc's mask files)
rm -rf subjob_* alloc
run_subjobs 10 1 setup -- app 2> /dev/null
expect "subjob numbers padded like seq -w" "subjob_01.out subjob_10.out" "$(ls subjob_01.out subjob_10.out | tr '\n' ' ' | sed 's/ $//')"

# 6. BENCH_PRELOAD: LD_PRELOAD only for the subjob's command, in front of an existing one
rm -rf subjob_*
touch "$TMP/libfake.so.1"
BENCH_PRELOAD="$TMP/libfake.so.1" run_subjobs 1 1 setup -- app --flag 2> /dev/null
expect "preload: srun runs env LD_PRELOAD=<lib> cmd" "yes" \
    "$(grep -q -- "--cpu-bind=verbose,cores .* env LD_PRELOAD=$TMP/libfake.so.1 app --flag\$" subjob_1.out && echo yes || echo no)"
rm -rf subjob_*
LD_PRELOAD=libother.so BENCH_PRELOAD="$TMP/libfake.so.1" run_subjobs 1 1 setup -- app 2> /dev/null
expect "preload: added before an LD_PRELOAD already set" "yes" \
    "$(grep -q -- "env LD_PRELOAD=$TMP/libfake.so.1:libother.so app\$" subjob_1.out && echo yes || echo no)"
rm -rf subjob_*
BENCH_PRELOAD="$TMP/libfake.so.1:$TMP/missing.so" run_subjobs 1 1 setup -- app 2> err.txt
expect "preload: missing library fails the subjob" "1" "$?"
expect "preload: reported, and no srun" "yes no" \
    "$(grep -q 'missing.so (BENCH_PRELOAD) does not exist' err.txt && echo yes || echo no) $([ -e subjob_1.out ] && echo yes || echo no)"
rm -rf subjob_*
BENCH_PRELOAD="" run_subjobs 1 1 setup -- app 2> /dev/null
expect "preload: empty BENCH_PRELOAD, command unchanged" "no" "$(grep -q 'LD_PRELOAD' subjob_1.out && echo yes || echo no)"

# 7. srun --wait: remaining tasks end 300 s (or SUBJOB_SRUN_WAIT) after the first one
rm -rf subjob_* alloc
run_subjobs 1 1 setup -- app 2> /dev/null
expect "wait: fallback srun has --wait=300" "yes" "$(grep -q -- '--mem-bind=local --wait=300 app' subjob_1.out && echo yes || echo no)"
rm -rf subjob_*
mkdir -p alloc && echo "mask_cpu:0x1" > alloc/subjob_1.cpubind
SUBJOB_SRUN_WAIT=60 run_subjobs 1 1 setup -- app 2> /dev/null
expect "wait: masked srun has --wait=SUBJOB_SRUN_WAIT" "yes" "$(grep -q -- '--mem-bind=local --wait=60 app' subjob_1.out && echo yes || echo no)"
rm -rf alloc

exit $((fails > 0))
