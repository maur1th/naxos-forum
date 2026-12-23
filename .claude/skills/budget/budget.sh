#!/bin/bash
# Run budget.py in the production forum container.
# Usage: budget.sh [--months N] [--add 'YYYY-MM-DD|AMOUNT|LABEL']... [--apply TOTAL]
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
args=""
[ $# -eq 0 ] || args="$(printf '%q ' "$@")"
exec ssh -i "${NAXOS_SSH_KEY:-$HOME/.ssh/tmaurin-change}" \
  -o IdentitiesOnly=yes -o BatchMode=yes -o ConnectTimeout=15 \
  ec2-user@geekattitude.org \
  "sudo -n docker exec -i -e DJANGO_SETTINGS_MODULE=naxos.settings forum python - $args" \
  < "$here/budget.py"
