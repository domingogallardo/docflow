#!/bin/zsh
umask 077
project_dir="${0:A:h:h}"
run_weekly_review() {
    source "$HOME/.docflow_env" || return 1
    cd "$project_dir" || return 1
    "${PYTHON_BIN:-python3}" -u utils/x_weekly_review.py run-weekly
}
if ! run_weekly_review; then
    /usr/bin/osascript -e 'display notification "Weekly X review failed. Check docflow-x-weekly.log in ~/Library/Logs." with title "Docflow"'
    exit 1
fi
