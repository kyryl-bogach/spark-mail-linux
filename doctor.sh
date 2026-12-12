#!/usr/bin/env bash
# Check the local installation without starting Spark Desktop or printing account data.
set -euo pipefail
root=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
config=${SPARK_CONFIG:-$root/spark.local.env}
if [ -f "$config" ]; then source "$config"; fi
app=$(readlink -m "${SPARK_APP:-$root/app}")
prefix=$(readlink -m "${SPARK_PREFIX:-$root/prefix}")
wine=${SPARK_WINE:-$root/runtime/usr/bin/wine}
if [ -z "${SPARK_WINE:-}" ] && [ ! -x "$wine" ]; then wine=$(command -v wine || true); fi
exec python3 "$root/bin/spark-update.py" doctor "$root" "$app" "$prefix" "$wine"
