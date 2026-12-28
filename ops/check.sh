#!/bin/bash
# Read timestamped container logs on stdin. Never echo raw logs (may contain secrets).
set -eu
logs=$(cat)
latest=$(grep -F "[pipeline] {'fetched':" <<<"$logs" | tail -1)
if [[ -z "$latest" ]]; then
    echo "No completed poll within the monitoring window"
elif [[ "$latest" =~ "'alert_failed': "[1-9] ]]; then
    echo "Slack delivery failed during the last poll"
elif [[ "$latest" == *"'fetched': 0,"* ]]; then
    echo "No articles returned by any feed"
fi
