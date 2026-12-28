#!/bin/bash
set -eu
jq -e --arg sha "$1" '
  .workflow_runs[0] |
  .head_sha == $sha and .head_branch == "main" and .event == "push"
  and .status == "completed" and .conclusion == "success"
' >/dev/null
