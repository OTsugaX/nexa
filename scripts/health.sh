#!/bin/sh
# Health check simples: heartbeat recente e processo vivo.
# Uso: NEXA_HOME=/caminho/da/nexa ./health.sh
BASE="${NEXA_HOME:-$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)}"
HB="$BASE/heartbeat"
LIMITE="${NEXA_HEARTBEAT_LIMITE:-180}"

if [ ! -f "$HB" ]; then
  echo "SEM HEARTBEAT ($HB)"
  exit 1
fi

AGORA=$(date +%s)
MOD=$(date -r "$HB" +%s 2>/dev/null || stat -c %Y "$HB")
IDADE=$((AGORA - MOD))

if [ "$IDADE" -gt "$LIMITE" ]; then
  echo "HEARTBEAT ATRASADO: ${IDADE}s (limite ${LIMITE}s)"
  exit 1
fi

echo "ok: heartbeat ha ${IDADE}s"
