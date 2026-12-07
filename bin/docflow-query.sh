#!/usr/bin/env bash
set -euo pipefail

if [ -f "${HOME}/.docflow_env" ]; then
  source "${HOME}/.docflow_env"
fi

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
exec "${PYTHON_BIN:-python3}" "${REPO_DIR}/query_articles.py" "$@"
