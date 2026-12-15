#!/bin/bash
# Run all tests:  bash tests/run.sh
# Needs python3 and bash; the viewer test also needs Node.js (loaded as a module on
# VSC clusters if `node` is not available, skipped otherwise). No Slurm or JUBE needed.
cd "$(dirname "$0")/.." || exit 1
failed=()

py_test() {  # name, test file: run it as a script (not `-m unittest tests/...`: some Python
    # modules, e.g. Python-bundle-PyPI, ship their own `tests` package that shadows this
    # directory); show only the summary and failures
    echo "== $1"
    local out
    out=$(python3 -W ignore::ResourceWarning "$2" 2>&1) || failed+=("$1")
    echo "$out" | grep -E "^(FAIL|ERROR):|^Ran |^OK|^FAILED"
}

py_test check_alloc.py tests/test_check_alloc.py

echo "== job.slurm lifecycle"
bash tests/test_job_lifecycle.sh || failed+=(job_lifecycle)

echo "== subjob.sh"
bash tests/test_subjob.sh || failed+=(subjob)

echo "== mem_peak.sh, cpu_stats.sh"
bash tests/test_stats.sh || failed+=(stats)

py_test serve.py tests/test_serve.py

echo "== viewer"
if ! command -v node > /dev/null; then
    module load nodejs > /dev/null 2>&1 || true
fi
if command -v node > /dev/null; then
    node tests/test_viewer.js || failed+=(viewer)
else
    echo "skipped: Node.js not available"
fi

echo
if [[ ${#failed[@]} -eq 0 ]]; then
    echo "all tests passed"
else
    echo "FAILED: ${failed[*]}"
    exit 1
fi
