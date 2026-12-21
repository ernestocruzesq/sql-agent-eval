#!/bin/bash
set -euo pipefail
cd /data
psql -v ON_ERROR_STOP=1 -q -U "$POSTGRES_USER" -d "$POSTGRES_DB" -f install.sql >/dev/null
echo "AdventureWorks loaded"
