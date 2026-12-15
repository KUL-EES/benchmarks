#!/bin/bash
# Runs JUBE on this framework with your own settings and cases. Your "home" directory is
# the repository that has this one as a git submodule (or BENCH_HOME, or, without either,
# this directory itself). Its local.yaml and local_cases.yaml are used instead of the
# templates here (it goes first on JUBE_INCLUDE_PATH), and the output goes to its runs/.
#   ./run.sh -t sofia zen5_dense icon aquaplanet strong   # jube run main.yaml -o <home>/runs ...
#   ./run.sh continue --id N                              # jube continue <home>/runs --id N
#   ./run.sh result --id N                                # (also analyse, info, status, log, output)
# Can be called through a symbolic link, e.g. <home>/run.sh -> framework/run.sh.
# BENCH_RUNS=<dir> uses another output directory (e.g. for tests).
here=$(cd "$(dirname "$(readlink -f "$0")")" && pwd) || exit 1
home=${BENCH_HOME:-$(git -C "$here" rev-parse --show-superproject-working-tree 2> /dev/null)}
home=$(cd "${home:-$here}" && pwd) || exit 1
[[ $home == "$here" ]] || export JUBE_INCLUDE_PATH="$home${JUBE_INCLUDE_PATH:+:$JUBE_INCLUDE_PATH}"
command -v jube > /dev/null || { echo "run.sh: load JUBE first: module load JUBE/2.7.1-GCCcore-14.2.0" >&2; exit 1; }
runs=$(cd "$home" && realpath -m "${BENCH_RUNS:-runs}")
# JUBE resolves this framework's include paths relative to the directory it starts in
cd "$here" || exit 1
case "${1:-}" in
    continue|result|analyse|info|status|log|output) cmd=$1; shift; exec jube "$cmd" "$runs" "$@" ;;
    *) exec jube run main.yaml -o "$runs" "$@" ;;
esac
