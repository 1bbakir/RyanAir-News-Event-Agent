#!/bin/bash
set -euo pipefail
cd /var/lib/ryanair
exec 9>deploy.lock
flock -n 9 || exit 0
repo=1bbakir/RyanAir-News-Event-Agent
app=ryanair-agent
envfile=/home/ubuntu/ryanair-agent/.env
remote=https://github.com/$repo.git
head_sha() { git ls-remote --exit-code "$remote" refs/heads/main | cut -f1; }
sha=$(head_sha)
[[ $sha =~ ^[0-9a-f]{40}$ ]]
if [[ $(docker inspect -f '{{index .Config.Labels "revision"}}' "$app") == "$sha" ]]; then
    exit 0
fi
if [[ -f rejected && $(cat rejected) == "$sha" ]]; then
    echo "Previously rejected $sha; investigate before retrying"
    exit 1
fi
runs=$(curl -fsS --max-time 25 "https://api.github.com/repos/$repo/actions/workflows/ci.yml/runs?branch=main&event=push&head_sha=$sha&per_page=1")
if ! bash /opt/ryanair/eligible.sh "$sha" <<<"$runs"; then
    echo "Waiting for successful main CI: $sha"
    exit 0
fi
stage=$(mktemp -d)
trap 'rm -rf -- "$stage"' EXIT
git clone -q --depth 1 --branch main "$remote" "$stage"
[[ $(git -C "$stage" rev-parse HEAD) == "$sha" ]] || exit 0
image=$app:$sha
docker build --label "revision=$sha" -t "$image" "$stage"
docker run --rm --network none -v "$stage/tests:/app/tests:ro" -v "$stage/week1:/app/week1:ro" \
    "$image" python -m pytest -q -p no:cacheprovider
[[ $(head_sha) == "$sha" ]] || exit 0
test -s "$envfile"
docker volume inspect ryanair-chroma >/dev/null
docker inspect "$app-previous" >/dev/null 2>&1 && docker rm "$app-previous"
docker rename "$app" "$app-previous"
rollback() {
    echo "Rolling back $sha"
    docker rm -f "$app" || true
    docker rename "$app-previous" "$app"
    docker start "$app"
    echo "$sha" > rejected
}
trap 'rollback; rm -rf -- "$stage"' EXIT
docker stop "$app-previous"
docker run -d --name "$app" --restart unless-stopped --log-opt max-size=10m --log-opt max-file=3 \
    --env-file "$envfile" -v ryanair-chroma:/app/chroma_db "$image"
for i in {1..60}; do
    sleep 5
    logs=$(docker logs "$app" 2>&1)
    if [[ "$logs" == *"Starting to receive messages"* && "$logs" == *"[pipeline] {'fetched':"* &&
          $(docker inspect -f '{{.State.Running}} {{.RestartCount}}' "$app") == 'true 0' ]]; then
        trap 'rm -rf -- "$stage"' EXIT
        docker tag "$image" "$app:latest"
        rm -f rejected
        echo "Deployed $sha"
        exit 0
    fi
done
exit 1
