#!/usr/bin/env bash
set -euo pipefail

LABEL="${1:-snapshot}"
echo "=== MEM_SNAPSHOT: ${LABEL} ==="
echo "timestamp=$(date -Iseconds)"
echo "--- sysctl vm.swapusage ---"
sysctl vm.swapusage 2>&1 || echo "unavailable"
echo "--- memory_pressure -Q ---"
memory_pressure -Q 2>&1 || echo "unavailable"
echo "--- pmset -g therm ---"
pmset -g therm 2>&1 || echo "unavailable"
echo "--- mlx-serve ps ---"
PIDS=$(pgrep -f "/mlx-serve" 2>/dev/null || true)
if [ -n "${PIDS}" ]; then
  # shellcheck disable=SC2086
  ps -o pid,rss,vsz,%mem,etime,comm -p ${PIDS} 2>&1 || echo "ps_failed"
else
  echo "no_mlx_serve_process"
fi
