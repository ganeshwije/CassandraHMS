#!/usr/bin/env bash
# Installs every Cassandra module into a throw-away database and runs the tests.
# Usage: scripts/run-tests.sh [module,module,...]
set -euo pipefail
cd "$(dirname "$0")/.."
MODULES="${1:-$(ls -d addons/cassandra_* | xargs -n1 basename | paste -sd, -)}"
DB="hms_test_$(date +%s)"
docker compose up -d db
docker compose run --rm -T hms odoo \
  -d "$DB" -i "$MODULES" --test-tags "$(echo "$MODULES" | sed 's/\([^,]*\)/\/\1/g')" \
  --stop-after-init --log-level=test
