#!/bin/bash
# Installs the leak check (tools/leak_check) as git hooks of this repository, for when it
# is a submodule of your own (private) repository: commits here are then stopped if they
# match a pattern in <your repository>/leak_patterns.txt. Run once per clone.
cd "$(dirname "$(readlink -f "$0")")/.." || exit 1
[[ -n $(git rev-parse --show-superproject-working-tree) ]] || { echo "install_leak_check: this repository is not a submodule" >&2; exit 1; }
hooks=$(git rev-parse --path-format=absolute --git-path hooks) || exit 1
mkdir -p "$hooks"
for h in pre-commit commit-msg; do
    ln -sfn "$PWD/tools/leak_check/$h" "$hooks/$h" || exit 1
done
echo "leak check installed in $hooks"
