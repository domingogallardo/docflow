#!/usr/bin/env bash
set -euo pipefail

if [[ -r "${HOME}/.docflow_env" ]]; then
    source "${HOME}/.docflow_env"
fi

repo_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$repo_dir"
python_bin="${PYTHON_BIN:-python3}"

"$python_bin" -m utils.classify_post_topics_2026 --all

# Share the operational index lock with the ingestion wrappers.
source "${DOCFLOW_LOCK_HELPER:-/Users/domingo/Programacion/computer-ops/ops/bin/docflow_lock.sh}"
"$python_bin" -m utils.classify_post_topics_2026 --integrate
