#!/usr/bin/env bash
set -euo pipefail

export PATH="/usr/local/bin:/usr/bin:/bin:${PATH:-}"
WORKSPACE="/home/soaad/Downloads/gsoc_2027_workspace"
LOG_DIR="$WORKSPACE/logs"
mkdir -p "$LOG_DIR"

cd "$WORKSPACE"

# Load GITHUB_TOKEN / GH_TOKEN from .env if present
if [ -f "$WORKSPACE/.env" ]; then
  set -a
  # shellcheck disable=SC1091
  source "$WORKSPACE/.env"
  set +a
fi

echo "=== $(date -Is) Starting daily OSS issue aggregator ==="
python3 "$WORKSPACE/scripts/aggregate_issues.py"
echo "=== $(date -Is) Finished ==="
