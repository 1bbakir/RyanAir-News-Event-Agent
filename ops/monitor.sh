#!/bin/bash
set -euo pipefail
cd /var/lib/ryanair
app=ryanair-agent
envfile=/home/ubuntu/ryanair-agent/.env
setting() { sed -n "s/^$1=//p" "$envfile" | head -1; }
issues=()
if systemctl is-failed --quiet ryanair-deploy.service; then
    issues+=("Deployment failed; check the deployment journal")
fi
usage=$(df -P / | awk 'NR==2 {print $5+0}')
if (( usage >= 85 )); then issues+=("Root disk usage at or above 85%"); fi
if [[ $(docker inspect -f '{{.State.Running}}' "$app" 2>/dev/null || true) != true ]]; then
    issues+=("Bot container is not running")
else
    minutes=$(setting POLL_MINUTES)
    [[ $minutes =~ ^[1-9][0-9]*$ ]] || minutes=15
    window=$((2 * minutes + 5))
    if logs=$(docker logs --timestamps --since "${window}m" "$app" 2>&1); then
        issue=$(bash /opt/ryanair/check.sh <<<"$logs")
        started=$(docker inspect -f '{{.State.StartedAt}}' "$app")
        age=$(( $(date +%s) - $(date -d "$started" +%s) ))
        if [[ -n "$issue" && ( "$issue" != "No completed"* || $age -gt 300 ) ]]; then
            issues+=("$issue")
        fi
        if [[ $(grep -c 'news watcher started' <<<"$logs") -gt 3 ]]; then
            issues+=("News watcher repeatedly restarted")
        fi
    else
        issues+=("Cannot read bot logs")
    fi
fi
status="${issues[*]:-healthy}"
echo "$status"
previous=$(cat status 2>/dev/null || echo healthy)
if [[ "$status" == "$previous" ]]; then exit 0; fi
if [[ -f slack-enabled ]]; then
    message="Ryanair agent on EC2: $status"
    if [[ "$status" == healthy ]]; then message="Ryanair agent on EC2 recovered: $previous"; fi
    printf 'Authorization: Bearer %s\n' "$(setting SLACK_BOT_TOKEN)" |
        curl --max-time 15 -fsS -H @- --data-urlencode "channel=$(setting SLACK_ALERT_CHANNEL)" \
        --data-urlencode "text=$message" https://slack.com/api/chat.postMessage |
        jq -e '.ok == true' >/dev/null
fi
echo "$status" > status.tmp
mv status.tmp status
