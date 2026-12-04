#!/bin/sh
# Publica a NEXA para um repositorio GitHub vazio.
# Uso: ./scripts/publicar.sh <url> [--main]
# Ex.: ./scripts/publicar.sh https://github.com/<usuario>/<repo>.git
# Ex.: ./scripts/publicar.sh --main https://github.com/<usuario>/<repo>.git

URL=""
MAIN=0

while [ $# -gt 0 ]; do
  case "$1" in
    --main) MAIN=1; shift ;;
    -h|--help) echo "uso: $0 <url> [--main]"; exit 0 ;;
    -*) echo "ARG INVALIDO: $1"; exit 2 ;;
    *) URL="$1"; shift ;;
  esac
done

if [ -z "$URL" ]; then
  echo "SEM ARGUMENTO"
  echo "uso: $0 <url>  (ou: $0 --main <url>)"
  exit 2
fi

BASE="$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)"
cd "$BASE" || exit 1

echo "== GATE DE SEGURANCA =="

for f in config.env rcon.env sftp.env discord_webhook.txt; do
  if git ls-files --error-unmatch "$f" >/dev/null 2>&1; then
    echo "FALHA NO GATE: segredo versionado: $f"
    exit 1
  fi
done

if git log --all --oneline 2>/dev/null | grep -qiE '(^|[^a-z0-9_.-])(config|rcon|sftp)[._-]env|discord_webhook'; then
  echo "FALHA NO GATE: segredo detectado no historico"
  exit 1
fi

echo "== TESTES =="

python3 -m unittest discover -s tests -q
RC=$?
if [ "$RC" -ne 0 ]; then
  echo "FALHA NO GATE: testes falharam (${RC}); push abortado"
  exit 1
fi
echo "TESTES OK"

echo "== COMMITS =="
git log --oneline -n 20
echo "TOTAL: $(git rev-list --count HEAD)"

if [ "$MAIN" = "1" ]; then
  git branch -m main
fi

git remote add origin "$URL" 2>/dev/null || git remote set-url origin "$URL"
git push origin HEAD
RC_PUSH=$?
if [ "$RC_PUSH" -ne 0 ]; then
  echo "FALHA NO PUSH: rc=${RC_PUSH}"
  exit "$RC_PUSH"
fi
echo "PUSH_OK"
