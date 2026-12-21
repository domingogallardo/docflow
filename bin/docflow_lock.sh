#!/usr/bin/env bash
# Prefer an explicitly configured helper or the existing computer-ops installation.
shared_helper="${DOCFLOW_LOCK_HELPER:-$HOME/Programacion/computer-ops/ops/bin/docflow_lock.sh}"
if [[ -n "${DOCFLOW_LOCK_HELPER:-}" || -f "$shared_helper" ]] && [[ ! "$shared_helper" -ef "${BASH_SOURCE[0]}" ]]; then
  source "$shared_helper"
  return
fi

# Source from a set -e wrapper before any ingestion or index writes.
# FD 9 is inherited by nested wrappers; reacquiring that same open descriptor
# is safe, while an independent invocation gets EX_TEMPFAIL (75).
DOCFLOW_LOCK_FILE="${DOCFLOW_LOCK_FILE:-${HOME}/Library/Logs/remotecontrol/docflow-all.lock}"
mkdir -p "$(dirname "${DOCFLOW_LOCK_FILE}")"
# macOS /dev/fd paths do not pass bash's -ef test for the underlying inode.
# Inspect the inherited descriptor itself rather than trusting an env marker.
if ! /usr/bin/python3 - "${DOCFLOW_LOCK_FILE}" <<'PY'
import os
import stat
import sys
try:
    descriptor = os.fstat(9)
    valid = stat.S_ISREG(descriptor.st_mode) and os.path.samestat(descriptor, os.stat(sys.argv[1]))
except OSError:
    valid = False
sys.exit(0 if valid else 1)
PY
then
  exec 9>>"${DOCFLOW_LOCK_FILE}"
fi
if /usr/bin/lockf -t 0 9; then
  export DOCFLOW_LOCK_FILE
else
  docflow_lock_status=$?
  if [ "${docflow_lock_status}" -eq 75 ]; then
    echo "Docflow is already running; no work started (exit 75)." >&2
  else
    echo "Docflow lock acquisition failed (exit ${docflow_lock_status})." >&2
  fi
  exit "${docflow_lock_status}"
fi
