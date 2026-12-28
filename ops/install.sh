#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
install -d -m 700 /var/lib/ryanair /opt/ryanair
install -m 755 check.sh eligible.sh deploy.sh monitor.sh /opt/ryanair/
for job in monitor deploy; do
    cat > "/etc/systemd/system/ryanair-$job.service" <<EOF
[Unit]
Description=Ryanair agent $job
After=network-online.target docker.service
Wants=network-online.target docker.service
[Service]
Type=oneshot
ExecStart=/opt/ryanair/$job.sh
TimeoutStartSec=20min
UMask=0077
EOF
    cat > "/etc/systemd/system/ryanair-$job.timer" <<EOF
[Unit]
Description=Periodically run Ryanair $job
[Timer]
OnBootSec=3min
OnUnitInactiveSec=2min
AccuracySec=10s
[Install]
WantedBy=timers.target
EOF
done
systemctl daemon-reload
systemctl enable --now ryanair-monitor.timer
if [[ ${1:-} == --deploy ]]; then systemctl enable --now ryanair-deploy.timer; fi
