# EC2 runbook

[Agent CI](../.github/workflows/ci.yml) builds the Docker image and runs offline tests
on pull requests and pushes to main. CI uses no production credentials.
The EC2 host checks the public repository every two minutes. Only a successful
push run for the current main SHA qualifies. EC2 builds that exact commit in a
temporary directory and tests it before stopping the old bot. This is a local
rebuild, not a transfer of the CI image. Protect main and review workflow and
Dockerfile changes: deployed application code can access production secrets.

## Install on an existing Ubuntu host

Requires Docker, systemd, curl, jq, git, flock, a running ryanair-agent container,
the ryanair-chroma volume and a mode-600 /home/ubuntu/ryanair-agent/.env.
Run from a reviewed checkout. Host scripts are installed separately: repeat the
install after changes to ops. No SSH key or AWS credentials go into GitHub.

~~~sh
sudo bash ops/install.sh                 # monitoring only on initial install
sudo bash ops/install.sh --deploy        # enable CD after merging CI
sudo systemctl list-timers 'ryanair-*'
sudo journalctl -u ryanair-deploy -u ryanair-monitor --since today
sudo docker logs --since 40m ryanair-agent
~~~

## Monitoring

The host logs status every two minutes. It checks the container, restart loops,
deployment service failures, root disk usage (85%), zero fetched articles,
failed alert deliveries and missing completed polls (two intervals plus five
minutes, with a five-minute startup grace period). It reads the existing watcher
log format; update check.sh if that changes. A healthy poll need not send alerts.

Optional Slack: create /var/lib/ryanair/slack-enabled with sudo touch to notify
the configured alert channel on state changes. Remove that flag to disable.
Delivery uses the existing bot token; failed notices are retried on subsequent
checks while the condition persists. Check the journal if Slack itself fails.
This monitor cannot report a complete EC2 outage or prove ongoing Slack socket
connectivity. Use an external host alarm for that separately.

## Rollout and recovery

A short interruption avoids two concurrent watchers. If the new bot does not
connect to Slack and complete a poll within five minutes, the previous container
is restored. A rejected SHA is blocked until a new commit or manual retry.
Check logs first. For CI failures, fix main or rerun the original push workflow.
For deployment failures, inspect the journal, fix the cause, then retry:

~~~sh
sudo rm -f /var/lib/ryanair/rejected
sudo systemctl start ryanair-deploy.service
~~~

To pause deployments, stop the timer and wait for the service to finish.
For manual rollback, confirm ryanair-agent-previous exists before stopping the bot:

~~~sh
sudo systemctl disable --now ryanair-deploy.timer
sudo systemctl is-active ryanair-deploy.service  # wait for inactive
sudo docker inspect --format '{{.Name}}' ryanair-agent-previous &&
  sudo docker stop ryanair-agent &&
  sudo docker rename ryanair-agent "ryanair-agent-held-$(date +%s)" &&
  sudo docker rename ryanair-agent-previous ryanair-agent &&
  sudo docker start ryanair-agent
~~~

Re-enable the timer after fixing main. Rollback does not revert Supabase or
ChromaDB. Keep migrations backwards compatible. Review disk use with
sudo docker system df and remove obsolete image tags individually; never
delete the shared Chroma volume.
