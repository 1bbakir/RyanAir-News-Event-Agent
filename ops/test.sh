#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
poll() { echo "timestamp [pipeline] {'fetched': $1, 'alert_failed': $2}" | bash check.sh; }
[[ -z $(poll 26 0) ]]
[[ $(poll 0 0) == "No articles"* ]]
[[ $(poll 2 1) == "Slack delivery"* ]]
[[ $(bash check.sh </dev/null) == "No completed"* ]]
run='{"workflow_runs":[{"head_sha":"abc","head_branch":"main","event":"push","status":"completed","conclusion":"success"}]}'
bash eligible.sh abc <<<"$run"
if bash eligible.sh def <<<"$run"; then exit 1; fi
if bash eligible.sh abc <<<"${run/success/failure}"; then exit 1; fi
if bash eligible.sh abc <<<"${run/push/pull_request}"; then exit 1; fi
echo "Monitoring and deployment gate tests passed"
