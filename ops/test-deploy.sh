#!/bin/bash
# Run the real deployment script with stubbed GitHub and Docker, never the live bot.
set -euo pipefail
cd "$(dirname "$0")"
sandbox=$(mktemp -d)
trap 'rm -rf -- "$sandbox"' EXIT
export sandbox
export sha=0123456789abcdef0123456789abcdef01234567
touch "$sandbox/env"
cp eligible.sh "$sandbox/"
sed -e "s|/var/lib/ryanair|$sandbox|g" -e "s|/opt/ryanair|$sandbox|g" \
    -e "s|^envfile=.*|envfile=$sandbox/env|" deploy.sh > "$sandbox/run"
echo test > "$sandbox/env"
git() {
    case "$1" in
        ls-remote|-C) echo "$sha";;
        clone) return 0;;
    esac
}
curl() {
    printf '{"workflow_runs":[{"head_sha":"%s","head_branch":"main","event":"push","status":"completed","conclusion":"%s"}]}' "$sha" "$result"
}
docker() {
    echo "$*" >> "$sandbox/commands"
    case "$1" in
        inspect)
            if [[ "$2" == ryanair-agent-previous ]]; then return 1; fi
            if [[ "$3" == *Running* ]]; then echo "true 0"; fi;;
        logs)
            if [[ $ready == yes ]]; then echo "Starting to receive messages [pipeline] {'fetched': 5}"; fi;;
    esac
}
sleep() { :; }
export -f git curl docker sleep
result=failure ready=no bash "$sandbox/run"
! grep -q '^stop ' "$sandbox/commands" || exit 1
if result=success ready=no bash "$sandbox/run"; then exit 1; fi
grep -q '^start ryanair-agent$' "$sandbox/commands"
grep -q "$sha" "$sandbox/rejected"
rm "$sandbox/rejected"
result=success ready=yes bash "$sandbox/run"
grep -q '^tag .*:latest' "$sandbox/commands"
echo "Deployment and rollback simulations passed"
